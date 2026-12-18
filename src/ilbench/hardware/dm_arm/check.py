import argparse
import math
import sys

from lerobot.motors.dynamixel import DynamixelMotorsBus

from ...config import load
from .can import MotorBus, MotorParam
from .feedback import LeaderReader
from .params import preflight_ports
from .robot import follower_motors
from .teleoperator import leader_motors


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(description="DM 机械臂只读硬件检查")
    parser.add_argument("--side", choices=("all", "leader", "follower"), default="all")
    parser.add_argument("--motion-params", action="store_true", help="从臂失能时只读核对反馈量程和运动参数")
    opts, overrides = parser.parse_known_args(argv)
    if opts.motion_params and opts.side == "leader":
        parser.error("--motion-params 需要 --side follower 或 all")
    c = load(overrides)
    sides = {"leader": ("teleoperator",), "follower": ("robot",), "all": ("robot", "teleoperator")}
    preflight_ports(c, sides=sides[opts.side])
    if opts.side in ("all", "follower"):
        check_follower(c, motion_params=opts.motion_params)
    if opts.side in ("all", "leader"):
        check_leader(c)
    return 0


def check_motion_params(bus: MotorBus, motors: dict) -> None:
    """以驱动解码表为基准，核对设备当前量程。禁止自动修改标定。"""
    bus.refresh_positions(motors)
    if any(m.status_code != 0 for m in motors.values()):
        raise RuntimeError("未确认从臂全部失能，取消运动参数检查")
    ranges = (MotorParam.PMAX, MotorParam.VMAX, MotorParam.TMAX)
    params = (*ranges, MotorParam.SW_VER, MotorParam.CTRL_MODE, MotorParam.MAX_SPD,
              MotorParam.ACC, MotorParam.DEC, MotorParam.DAMP, MotorParam.KP_APR, MotorParam.KI_APR)
    errors = []
    for name, motor in motors.items():
        values = {}
        for param in params:
            value = bus.read_motor_param(motor, param)
            if value is None or not math.isfinite(value):
                errors.append(f"{name} {param.name} 读取失败")
            values[param] = value
        print(name, " ".join(f"{key.name}={value}" for key, value in values.items()))
        for param, expected in zip(ranges, bus.LIMITS[motor.motor_type]):
            value = values[param]
            if param == MotorParam.VMAX:
                if value is not None and value <= 0:
                    errors.append(f"{name} VMAX 必须为正数")
                elif value is not None and value != expected:
                    print(f"  {name} VMAX 型号默认={expected}，连接时按设备值 {value} 解码")
            elif value is not None and not math.isclose(value, expected, rel_tol=1e-6):
                errors.append(f"{name} {param.name} 设备={value}，驱动={expected}")
    if errors:
        raise RuntimeError("运动参数核对失败：" + "；".join(errors))
    print("量程检查通过，速度按每轴 VMAX 解码。当前参数为失能时读数。")


def check_follower(config, *, motion_params: bool = False) -> None:
    bus = MotorBus(config.robot.args.port, int(config.robot.args.baudrate))
    print(f"[follower] {config.robot.args.port}")
    try:
        bus.connect()
        motors = follower_motors()
        for motor in motors.values():
            bus.add_motor(motor)
        if motion_params:
            check_motion_params(bus, motors)
            return
        for name, motor in motors.items():
            for _ in range(3):
                bus.refresh_motor_status(motor)
            mode = bus.read_motor_param(motor, MotorParam.CTRL_MODE)
            status = "OK" if mode is not None else "NO RESPONSE"
            print(f"  {name:<8} id=0x{motor.slave_id:02X} type={motor.motor_type.name:<8} {status}")
    finally:
        bus.close()


def check_leader(config) -> None:
    print(f"[leader] {config.teleoperator.args.port}")
    for name, value in read_leader_positions(config).items():
        print(f"  {name:<8} present={value}")


def read_leader_positions(config) -> dict[str, int]:
    reader = LeaderReader(config)
    args = config.teleoperator.args
    bus = DynamixelMotorsBus(
        port=args.port,
        motors=leader_motors(bool(args.has_gripper)),
    )
    try:
        bus.connect(handshake=False)
        bus.set_baudrate(int(args.baudrate))
        positions = reader.read(lambda: bus.sync_read("Present_Position", normalize=False))
        missing = [name for name in bus.motors if positions.get(name) is None]
        if missing:
            raise RuntimeError("无反馈：" + ", ".join(missing))
        return positions
    finally:
        if bus.is_connected:
            bus.disconnect(disable_torque=False)


if __name__ == "__main__":
    raise SystemExit(main())
