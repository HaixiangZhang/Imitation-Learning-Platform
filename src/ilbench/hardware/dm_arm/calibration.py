import argparse
import sys
import time

from ...config import load
from .can import MotorBus, MotorParam
from .params import preflight_ports
from .robot import follower_motors
from .runtime import leader_config
from .teleoperator import DMLeader


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(description="DM 机械臂零位/中点标定")
    parser.add_argument("--side", choices=("follower", "leader"), required=True)
    opts, overrides = parser.parse_known_args(argv)
    c = load(overrides)
    sides = {"leader": ("teleoperator",), "follower": ("robot",), "all": ("robot", "teleoperator")}
    preflight_ports(c, sides=sides[opts.side])
    if opts.side == "follower":
        calibrate_follower(c)
    else:
        calibrate_leader(c)
    return 0


def calibrate_follower(config) -> None:
    bus = MotorBus(config.robot.args.port, int(config.robot.args.baudrate))
    motors = follower_motors()
    try:
        bus.connect()
        for name, motor in motors.items():
            bus.add_motor(motor)
            for _ in range(3):
                bus.refresh_motor_status(motor)
                time.sleep(0.01)
            if bus.read_motor_param(motor, MotorParam.CTRL_MODE) is None:
                raise RuntimeError(f"无法读取 {name}（{motor.motor_type.name}），请检查供电、CAN 和 ID")
            print(f"{name}: connected")
        for name, motor in motors.items():
            bus.set_zero_position(motor)
            print(f"{name}: zero position set")
    finally:
        bus.close()


def calibrate_leader(config) -> None:
    leader = DMLeader(leader_config(config))
    try:
        leader.connect()
        if "gripper" in leader.bus.motors:
            leader.bus.write("Torque_Enable", "gripper", 0, normalize=False)
        target_mid = 2048
        for name in leader.bus.motors:
            if name == "gripper":
                continue
            position = leader.bus.read("Present_Position", name, normalize=False)
            offset = target_mid - position
            leader.bus.write("Homing_Offset", name, offset, normalize=False)
            print(f"{name}: present={position}, offset={offset}")
        print("Homing_Offset:", leader.bus.sync_read("Homing_Offset", normalize=False))
        print("Present_Position:", leader.bus.sync_read("Present_Position", normalize=False))
        print("get_action():", leader.get_action())
    finally:
        leader.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())
