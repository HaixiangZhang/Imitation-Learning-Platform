import argparse
import math
import sys
import time

from ...config import load
from .params import preflight_ports
from .homing import HoldControl, disable, validate_hold_config
from .runtime import follower_kwargs


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(description="DM 从臂平滑复位")
    parser.add_argument("--speed", type=float, default=0.2, help="速度缩放 (0, 1]")
    parser.add_argument("--freq", type=float, default=200.0, help="控制频率 Hz")
    parser.add_argument("--smooth-time", type=float, default=2.0, help="期望归零时间秒")
    parser.add_argument("--max-step", type=float, default=0.05, help="单步最大变化 rad")
    parser.add_argument("--timeout", type=float, help="最大复位时间秒")
    parser.add_argument("--tolerance", type=float, help="到位容差 rad")
    gripper = parser.add_mutually_exclusive_group()
    gripper.add_argument("--open-gripper", action="store_true")
    gripper.add_argument("--close-gripper", action="store_true")
    opts, overrides = parser.parse_known_args(argv)
    c = load(overrides)
    c.teleoperator['freq'] = opts.freq
    if opts.timeout is not None:
        c.teleop['return_timeout_s'] = opts.timeout
        c.teleop['return_stall_s'] = min(opts.timeout, c.teleop.return_stall_s)
    if opts.tolerance is not None:
        c.teleop['return_tolerance_rad'] = opts.tolerance
    validate_hold_config(c)

    if not 0.0 < opts.speed <= 1.0:
        raise ValueError("--speed must be in (0, 1]")
    if not all(math.isfinite(x) and x > 0 for x in (opts.smooth_time, opts.max_step, opts.freq)):
        raise ValueError("--smooth-time, --max-step and --freq must be positive")
    preflight_ports(c, sides=("robot",))
    kwargs = follower_kwargs(c, with_cameras=False)
    kwargs["joint_velocity_scaling"] = opts.speed
    from .config import DMFollowerConfig
    from .robot import DMFollower

    follower = DMFollower(DMFollowerConfig(**kwargs))
    period = 1.0 / opts.freq
    try:
        print(f"connecting follower on {kwargs['port']}")
        follower.connect()
        control = HoldControl(c, follower)
        initial = control.capture()
        distance = max(map(abs, initial[:6]))
        cap = min(opts.max_step, distance * period / opts.smooth_time) if distance else opts.max_step
        gripper_goal = 0.0 if opts.open_gripper else 1.0 if opts.close_gripper else None
        while True:
            started = time.monotonic()
            _, reached = control.step(True, gripper_goal=gripper_goal, step_cap=cap)
            if reached:
                break
            time.sleep(max(0.0, period - (time.monotonic() - started)))
        print("reset finished")
    except KeyboardInterrupt:
        print("\ninterrupted")
    finally:
        disable(follower)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
