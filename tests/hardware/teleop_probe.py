"""主从臂遥操作探测脚本，手动执行。

文件名不含 ``test_`` 前缀，pytest 不会收集；也不要在 pytest 里 import 或执行。

默认 dry-run：只读主臂，按 5Hz 打印主臂动作和“将下发”的从臂动作，不连接从臂、不使能。
真实闭环必须同时显式给出 ``--execute`` 和 ``--yes``。
"""

from __future__ import annotations

import argparse
import sys
import time

PRINT_HZ = 5.0
JOINT_KEYS = [f"joint_{index}.pos" for index in range(1, 7)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="遥操作探测：默认 dry-run 只读主臂；必须 --execute 且 --yes 才驱动真实从臂",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="真实闭环（主臂 -> 从臂），必须同时给 --yes",
    )
    parser.add_argument("--yes", action="store_true", help="确认会驱动真实机械臂")
    parser.add_argument("--seconds", type=float, default=10.0, help="运行时长（秒），默认 10")
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="动作幅度缩放，默认 1.0；以起始位姿为基准缩小主臂偏移",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    opts, overrides = parser.parse_known_args(argv)
    if opts.execute and not opts.yes:
        print("会驱动真实机械臂，请追加 --yes 确认", file=sys.stderr)
        return 2
    if opts.seconds <= 0:
        parser.error("--seconds 必须大于 0")
    if opts.scale <= 0:
        parser.error("--scale 必须大于 0")

    from ilbench.config import load

    config = load(overrides)
    try:
        if opts.execute:
            return execute(config, opts.seconds, opts.scale)
        return dry_run(config, opts.seconds, opts.scale)
    except ImportError as exc:
        print(f"缺少依赖：{exc.name or exc}。请先 pip install -e .[robot]", file=sys.stderr)
        return 2


def dry_run(config, seconds: float, scale: float) -> int:
    from ilbench.hardware.dm_arm.runtime import leader_config
    from ilbench.hardware.dm_arm.teleoperator import DMLeader

    settings = leader_config(config)
    # 探测不需要键盘夹爪监听，避免占用 stdin。
    settings.keyboard_gripper = False
    leader = DMLeader(settings)
    print(
        f"[dry-run] 只读主臂 {settings.port} @ {settings.baudrate}，"
        f"{seconds:g}s；不连接从臂、不使能、不下发",
        flush=True,
    )
    try:
        # 只读：跳过 DMLeader.connect() 里的 configure()，避免写电机寄存器。
        leader.bus.connect(handshake=False)
    except Exception as exc:
        print(f"无法打开主臂串口 {settings.port}：{exc}", file=sys.stderr)
        print(
            "请检查串口是否存在或被占用（ls /dev/com-*），"
            "或用点路径覆盖 teleoperator.args.port=/dev/xxx。",
            file=sys.stderr,
        )
        return 1

    period = 1.0 / PRINT_HZ
    try:
        leader.bus.set_baudrate(settings.baudrate)
        started = time.monotonic()
        reference = None
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= seconds:
                break
            action = leader.get_action()
            if reference is None:
                reference = dict(action)
            target = scale_action(action, reference, reference, scale)
            print(f"{elapsed:5.1f}s 主臂 {format_action(action)}", flush=True)
            print(f"       下发 {format_action(target)}", flush=True)
            time.sleep(max(0.0, period - (time.monotonic() - started - elapsed)))
    except KeyboardInterrupt:
        print("\n已中断探测", flush=True)
    except Exception as exc:
        print(f"主臂读取失败（{settings.port} @ {settings.baudrate}），请检查串口、波特率、供电和 ID：{exc}", file=sys.stderr)
        return 1
    finally:
        if leader.bus.is_connected:
            leader.bus.disconnect(disable_torque=False)

    print("\ndry-run 结束：未连接从臂，未下发任何运动。")
    return 0


def execute(config, seconds: float, scale: float) -> int:
    from ilbench import hub

    hub.disable(config)
    from ilbench.hardware.dm_arm.params import preflight_ports, safety_limits
    from ilbench.hardware.dm_arm.robot import JOINT_NAMES, DMFollower
    from ilbench.hardware.dm_arm.runtime import follower_config, leader_config
    from ilbench.hardware.dm_arm.teleoperator import DMLeader

    try:
        preflight_ports(config)
    except ValueError as exc:
        print(f"串口预检失败：{exc}", file=sys.stderr)
        return 1

    limits = safety_limits(config)
    print("真实执行模式：即将驱动从臂。确认机械臂活动范围内无人、急停可用。", flush=True)
    print(f"  主臂串口 {config.teleoperator.args.port}，从臂串口 {config.robot.args.port}")
    if limits:
        for name, low, high, delta in zip(
            JOINT_NAMES, limits["lower"], limits["upper"], limits["max_delta"]
        ):
            print(f"  {name:<8} lower={low:+.3f} upper={high:+.3f} max_delta={delta:.3f}")
    else:
        print("  未配置 safety 限位：请先核对 configs/safety/*.yaml")

    settings = leader_config(config)
    settings.keyboard_gripper = False
    leader = DMLeader(settings)
    follower = DMFollower(follower_config(config, with_cameras=False))
    freq = float(config.teleoperator.get("freq", 200.0))
    period = 1.0 / freq
    code = 0
    try:
        print(f"连接主臂 {settings.port} …", flush=True)
        leader.connect()
        print(f"连接从臂 {config.robot.args.port} …（会先使能电机并让夹爪回零）", flush=True)
        follower.connect()
        reference_leader = leader.get_action()
        reference_follower = follower.get_observation()
        print(f"开始闭环遥操作 {seconds:g}s @ {freq:g}Hz；Ctrl-C 停止。", flush=True)
        started = time.monotonic()
        last_print = 0.0
        last_skip = 0.0
        while True:
            loop_start = time.monotonic()
            elapsed = loop_start - started
            if elapsed >= seconds:
                break
            action = leader.get_action()
            target = scale_action(action, reference_leader, reference_follower, scale)
            try:
                follower.send_action(target)
            except ValueError as exc:
                # 安全限位拒绝的动作不下发，从臂保持在上一个安全目标。
                if loop_start - last_skip >= 1.0:
                    print(f"跳过不安全动作：{exc}", flush=True)
                    last_skip = loop_start
            if loop_start - last_print >= 1.0 / PRINT_HZ:
                print(f"{elapsed:5.1f}s 主臂 {format_action(action)}", flush=True)
                print(f"       下发 {format_action(target)}", flush=True)
                last_print = loop_start
            sleep_time = period - (time.monotonic() - loop_start)
            if sleep_time > 0:
                time.sleep(sleep_time)
    except KeyboardInterrupt:
        print("\n已中断遥操作", flush=True)
    except Exception as exc:
        print(f"遥操作失败：{exc}", file=sys.stderr)
        code = 1
    finally:
        print("失能并断开从臂 …", flush=True)
        try:
            follower.disconnect()
        except Exception as exc:
            print(f"从臂断开失败：{exc}", file=sys.stderr)
        try:
            leader.disconnect()
        except Exception as exc:
            print(f"主臂断开失败：{exc}", file=sys.stderr)
    return code


def scale_action(action: dict, leader_ref: dict, follower_ref: dict, scale: float) -> dict:
    """按 --scale 缩放相对初始位姿的动作幅度，基准取从臂实际观测。"""
    target = {}
    for key, value in action.items():
        if not key.endswith(".pos"):
            continue
        base = float(follower_ref.get(key, value))
        target[key] = base + scale * (float(value) - float(leader_ref.get(key, value)))
    return target


def format_action(action: dict) -> str:
    parts = [
        f"{key.removesuffix('.pos')}={float(action[key]):+.2f}"
        for key in JOINT_KEYS
        if key in action
    ]
    if "gripper.pos" in action:
        parts.append(f"gripper={float(action['gripper.pos']):.2f}")
    return " ".join(parts)


if __name__ == "__main__":
    raise SystemExit(main())
