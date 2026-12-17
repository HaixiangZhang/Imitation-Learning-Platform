import argparse
import sys
import time

import numpy as np

from ...config import load
from .params import preflight_ports
from .robot import DMFollower
from .runtime import follower_kwargs

JOINTS = [f"joint_{index}" for index in range(1, 7)]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(description="DM 从臂平滑复位")
    parser.add_argument("--speed", type=float, default=0.2, help="速度缩放 (0, 1]")
    parser.add_argument("--freq", type=float, default=200.0, help="控制频率 Hz")
    parser.add_argument("--smooth-time", type=float, default=2.0, help="期望归零时间秒")
    parser.add_argument("--max-step", type=float, default=0.05, help="单步最大变化 rad")
    parser.add_argument("--timeout", type=float, default=30.0, help="最大复位时间秒")
    parser.add_argument("--tolerance", type=float, default=0.02, help="到位容差 rad")
    parser.add_argument("--open-gripper", action="store_true")
    parser.add_argument("--close-gripper", action="store_true")
    opts, overrides = parser.parse_known_args(argv)
    c = load(overrides)
    preflight_ports(c, sides=("robot",))

    if not 0.0 < opts.speed <= 1.0:
        raise ValueError("--speed must be in (0, 1]")
    if opts.smooth_time <= 0 or opts.max_step <= 0 or opts.freq <= 0:
        raise ValueError("--smooth-time, --max-step and --freq must be positive")
    kwargs = follower_kwargs(c, with_cameras=False)
    kwargs["joint_velocity_scaling"] = opts.speed
    from .config import DMFollowerConfig

    follower = DMFollower(DMFollowerConfig(**kwargs))
    period = 1.0 / opts.freq
    try:
        print(f"connecting follower on {kwargs['port']}")
        follower.connect()
        observation = follower.get_observation()
        starts = {name: observation[f"{name}.pos"] for name in JOINTS}
        if opts.open_gripper:
            gripper_target = 0.0
        elif opts.close_gripper:
            gripper_target = 1.0
        else:
            gripper_target = observation["gripper.pos"]
        started = time.time()
        last_print = 0.0
        while True:
            loop_start = time.time()
            elapsed = loop_start - started
            observation = follower.get_observation()
            alpha = min(elapsed / opts.smooth_time, 1.0)
            action = {}
            max_error = 0.0
            reached = True
            for name in JOINTS:
                reference = (1 - alpha) * starts[name]
                now = observation[f"{name}.pos"]
                delta = reference - now
                command = now + np.sign(delta) * opts.max_step if abs(delta) > opts.max_step else reference
                action[f"{name}.pos"] = command
                error = abs(now)
                max_error = max(max_error, error)
                if error > opts.tolerance:
                    reached = False
            action["gripper.pos"] = gripper_target
            follower.send_action(action)
            if elapsed - last_print >= 1.0:
                print(f"[{elapsed:5.1f}s] max error {max_error:.4f} rad")
                last_print = elapsed
            if reached or elapsed > opts.timeout:
                break
            sleep_time = period - (time.time() - loop_start)
            if sleep_time > 0:
                time.sleep(sleep_time)
        print("reset finished")
    except KeyboardInterrupt:
        print("\ninterrupted")
    finally:
        follower.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
