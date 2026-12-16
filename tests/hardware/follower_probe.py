"""从臂（达妙 DM，USB-CAN）只读探测脚本，手动执行。

文件名不含 ``test_`` 前缀，pytest 不会收集；也不要在 pytest 里 import 或执行。
只读：不使能、不切控制模式、不下发运动，只确认每个电机是否在线、CTRL_MODE 和位置。
"""

from __future__ import annotations

import argparse
import sys
import time

REPORT_HZ = 5.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="测试从臂：只读检查 DM 电机在线状态、CTRL_MODE 和位置（不使能、不下发运动）",
    )
    parser.add_argument(
        "--port",
        default=None,
        help="从臂串口（USB-CAN），默认取 configs/robot/dm_follower.yaml 的 args.port",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=None,
        help="从臂串口波特率，默认取 configs/robot/dm_follower.yaml 的 args.baudrate",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=3.0,
        help="位置采样时长（秒），默认 3，按 5Hz 采样",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    opts, overrides = parser.parse_known_args(argv)
    if opts.seconds < 0:
        parser.error("--seconds 不能为负数")

    from ilbench.config import load

    config = load(overrides)
    port = opts.port or str(config.robot.args.port)
    baudrate = opts.baudrate or int(config.robot.args.baudrate)
    try:
        return probe(port, baudrate, opts.seconds)
    except ImportError as exc:
        print(f"缺少依赖：{exc.name or exc}。请先 pip install -e .[robot]", file=sys.stderr)
        return 2


def probe(port: str, baudrate: int, seconds: float) -> int:
    from ilbench.hardware.dm_arm.can import MotorBus, MotorParam
    from ilbench.hardware.dm_arm.robot import follower_motors

    bus = MotorBus(port, baudrate)
    print(
        f"[从臂] 串口 {port} @ {baudrate}，只读探测 {seconds:g}s"
        "（不使能、不切模式、不下发运动）",
        flush=True,
    )
    try:
        bus.connect()
    except Exception as exc:
        print(f"无法打开从臂串口 {port}：{exc}", file=sys.stderr)
        print("请检查 USB-CAN 是否插好、串口是否被占用（ls /dev/com-*），或用 --port 指定。", file=sys.stderr)
        return 1

    motors = follower_motors()
    online: dict[str, bool] = {}
    ranges: dict[str, list[float]] = {name: [] for name in motors}
    try:
        print("读取 CTRL_MODE …", flush=True)
        for name, motor in motors.items():
            bus.add_motor(motor)
            for _ in range(3):
                bus.refresh_motor_status(motor)
            online[name] = bus.read_motor_param(motor, MotorParam.CTRL_MODE) is not None
            if online[name]:
                ranges[name].append(float(motor.position))

        period = 1.0 / REPORT_HZ
        started = time.monotonic()
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= seconds:
                break
            for name, motor in motors.items():
                if not online[name]:
                    continue
                bus.refresh_motor_status(motor)
                ranges[name].append(float(motor.position))
            tick = time.monotonic() - started - elapsed
            time.sleep(max(0.0, period - tick))
    except KeyboardInterrupt:
        print("\n已中断探测", flush=True)
    finally:
        bus.close()

    print()
    print(f"{'关节':<8}{'ID':<8}{'状态':<8}{'位置(rad)':<12}范围(rad)")
    for name, motor in motors.items():
        values = ranges[name]
        status = "OK" if online[name] else "无反馈"
        position = f"{values[-1]:+.3f}" if values else "--"
        span = f"{min(values):+.3f}~{max(values):+.3f}" if values else "--"
        print(f"{name:<10}0x{motor.slave_id:02X}    {status:<10}{position:<14}{span}")

    missing = [name for name in motors if not online[name]]
    print("无反馈关节: " + (", ".join(missing) if missing else "无"))
    if missing:
        print(
            "检查供电（24V）、CAN 接线、电机 ID 与串口是否对应。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
