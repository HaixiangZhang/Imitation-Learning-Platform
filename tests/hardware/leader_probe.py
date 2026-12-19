"""主臂（Dynamixel）只读探测脚本，手动执行。

文件名不含 ``test_`` 前缀，pytest 不会收集；也不要在 pytest 里 import 或执行。
只读：不使能电机、不写任何寄存器，用于确认串口、波特率、关节 ID 和读数是否正常。
"""

from __future__ import annotations

import argparse
import sys
import time

REPORT_HZ = 5.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="测试主臂：按 5Hz 只读打印 Dynamixel 关节位置（不使能、不写寄存器）",
    )
    parser.add_argument(
        "--port",
        default=None,
        help="主臂串口，默认取 configs/teleoperator/dm_leader.yaml 的 args.port",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=None,
        help="主臂波特率，默认取 configs/teleoperator/dm_leader.yaml 的 args.baudrate",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=5.0,
        help="探测时长（秒），默认 5，按 5Hz 打印",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    opts, overrides = parser.parse_known_args(argv)
    if opts.seconds <= 0:
        parser.error("--seconds 必须大于 0")

    from ilbench.config import load

    config = load(overrides)
    port = opts.port or str(config.teleoperator.args.port)
    baudrate = opts.baudrate or int(config.teleoperator.args.baudrate)
    has_gripper = bool(config.teleoperator.args.get("has_gripper", True))
    try:
        return probe(port, baudrate, has_gripper, opts.seconds)
    except ImportError as exc:
        print(f"缺少依赖：{exc.name or exc}。请先 pip install -e .[robot]", file=sys.stderr)
        return 2


def probe(port: str, baudrate: int, has_gripper: bool, seconds: float) -> int:
    from lerobot.motors.dynamixel import DynamixelMotorsBus

    from ilbench.hardware.dm_arm.teleoperator import leader_motors

    motors = leader_motors(has_gripper)
    bus = DynamixelMotorsBus(port=port, motors=motors)
    print(f"[主臂] 串口 {port} @ {baudrate}，只读探测 {seconds:g}s（不使能、不写寄存器）", flush=True)
    try:
        bus.connect(handshake=False)
    except Exception as exc:
        print(f"无法打开主臂串口 {port}：{exc}", file=sys.stderr)
        print("请检查串口是否存在或已被占用（ls /dev/com-*），或用 --port 指定。", file=sys.stderr)
        return 1

    samples: dict[str, list[float]] = {name: [] for name in motors}
    period = 1.0 / REPORT_HZ
    try:
        bus.set_baudrate(baudrate)
        started = time.monotonic()
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= seconds:
                break
            positions = bus.sync_read("Present_Position", normalize=False)
            row = []
            for name in motors:
                value = positions.get(name)
                if value is None:
                    row.append(f"{name}=--")
                    continue
                samples[name].append(float(value))
                row.append(f"{name}={value:+.0f}")
            print(f"{elapsed:5.1f}s  " + "  ".join(row), flush=True)
            tick = time.monotonic() - started - elapsed
            time.sleep(max(0.0, period - tick))
    except Exception as exc:
        print(f"主臂读取失败（{port} @ {baudrate}），请检查串口、波特率、供电和 ID：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断探测", flush=True)
    finally:
        if bus.is_connected:
            bus.disconnect(disable_torque=False)

    print("\n汇总（Present_Position 原始值）：")
    found = False
    for name in motors:
        values = samples[name]
        if not values:
            print(f"  {name:<8} 无读数")
            continue
        found = True
        print(f"  {name:<8} min={min(values):+.0f} max={max(values):+.0f} n={len(values)}")
    if not found:
        print("所有关节都无读数：检查主臂供电、串口、波特率和电机 ID。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
