"""DM 遥操作 CLI、设备预检和历史导入入口。"""

import argparse
import sys
import threading
import time

from ... import hub
from ...config import load
from . import following, homing
from .feedback import LeaderReader, LeaderReadFailure
from .following import LeaderLost, TrackingConflict, follow_sample, follow_target
from .homing import validate_hold_config, verify_disconnect
from .motion_safety import JOINT_NAMES, check_alignment, follow_rate, leader_change, positions, startup_limit
from .params import follow_lead_limits, preflight_ports, safety_limits
from .runtime import follower_config, leader_config
from .units import leader_angles

# 历史调用方仍从 teleop 导入私有名称，并可替换这个入口的时钟。
_follow_target = follow_target


class HoldControl(homing.HoldControl):
    @staticmethod
    def _now() -> float:
        return time.monotonic()


class AbsoluteFollow(following.AbsoluteFollow):
    @staticmethod
    def _now() -> float:
        return time.monotonic()


def read_follower_angles(config) -> list[float]:
    from .robot import DMFollower

    follower = DMFollower(follower_config(config, with_cameras=False))
    try:
        follower.connect(read_only=True)
        return positions(follower.get_observation())[:6]
    finally:
        follower.disconnect()


def read_mapped_angles(config) -> list[float]:
    from .check import read_leader_positions

    return leader_angles(read_leader_positions(config), leader_config(config))


def preflight_mapping(config) -> str:
    threshold = startup_limit(config)
    actual = read_follower_angles(config)
    return check_alignment(read_mapped_angles(config), actual, safety_limits(config), threshold)


def main(argv: list[str] | None = None) -> int:
    from .robot import DMFollower
    from .teleoperator import DMLeader

    parser = argparse.ArgumentParser(description="DM 主从臂绝对遥操作")
    parser.add_argument("--freq", type=float, default=None, help="控制频率 Hz")
    parser.add_argument("--duration", type=float, default=None, help="运行时长秒，默认一直运行")
    opts, overrides = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    c = load(overrides)
    hub.disable(c)
    freq = follow_rate(c, opts.freq)
    limits = safety_limits(c)
    if not limits:
        raise ValueError('遥操作需要完整的 DM safety 限位')
    reader = LeaderReader(c)
    preflight_ports(c)
    print(preflight_mapping(c))
    leader = DMLeader(leader_config(c))
    follower = DMFollower(follower_config(c, with_cameras=False), follow_limits=follow_lead_limits(c))
    try:
        print(f"connecting leader on {c.teleoperator.args.port}")
        leader.connect(reader=reader)
        positions(reader.read(leader.get_action))
        print(f"connecting follower on {c.robot.args.port}")
        follower.connect()
        follow = AbsoluteFollow(leader, follower, c, freq)
        print(f"absolute teleoperation requested at {freq:.0f} Hz; Ctrl+C to stop")
        last_report = None
        for action in follow.run(threading.Event(), duration=opts.duration):
            if follow.metrics is not last_report:
                joints = " ".join(f"{k}={v:+.2f}" for k, v in zip(JOINT_NAMES[:3], action))
                print(f"{joints} gripper={action[-1]:.2f}")
                last_report = follow.metrics
                print("follow", last_report)
    except KeyboardInterrupt:
        print("\nstopping teleoperation")
    finally:
        try:
            homing.disable(follower)
        finally:
            leader.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
