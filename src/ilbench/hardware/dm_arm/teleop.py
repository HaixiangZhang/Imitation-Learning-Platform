"""CLI 和 Web 共用的 DM 六轴绝对跟随。"""

import argparse
import math
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

from ... import hub
from ...config import load
from .feedback import LeaderReader, LeaderReadFailure
from .params import follow_lead_limits, preflight_ports, safety_limits
from .runtime import follower_config, leader_config
from .units import leader_angles

JOINT_NAMES = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')


def positions(observation: dict) -> list[float]:
    values = [float(observation[f'{name}.pos']) for name in JOINT_NAMES]
    if not all(math.isfinite(value) for value in values):
        raise ValueError('遥操作关节读数非有限数值，请检查主从臂反馈')
    return values


def follow_rate(config: dict, override: float | None = None) -> float:
    rate = float(config['teleoperator'].get('freq', 0) if override is None else override)
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError('teleoperator.freq 必须为有限正数')
    return rate


def startup_limit(config: dict) -> tuple[float, float]:
    value = config['teleop'].get('startup_max_error_rad')
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < math.pi:
        raise ValueError('teleop.startup_max_error_rad 必须是大于 0 且小于 π 的有限弧度值')
    tolerance = config['teleop'].get('startup_tolerance_rad')
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('teleop.startup_tolerance_rad 必须是非负有限弧度值')
    return float(value), float(tolerance)


def check_alignment(leader: list[float], follower: list[float], limits: dict, threshold: tuple[float, float]) -> str:
    """核对绝对跟随启动前的映射角差和从臂实测位置。"""
    if not limits or len(leader) < 6 or len(follower) < 6:
        raise ValueError('缺少六轴反馈或安全限位，无法检查主从映射')
    max_error, tolerance = threshold
    errors, gaps, warnings = [], [], []
    for i, name in enumerate(JOINT_NAMES[:6]):
        q, actual = leader[i], follower[i]
        if not math.isfinite(q) or not math.isfinite(actual):
            raise ValueError(f'{name} 主从反馈非有限值，无法检查映射')
        low, high = limits['lower'][i], limits['upper'][i]
        gap = abs(q - actual)
        gaps.append(gap)
        excess = max(low - actual, actual - high, 0.0)
        allowed = min(tolerance, limits['max_delta'][i])
        if actual < low - allowed or actual > high + allowed:
            errors.append(f'{name} 从臂 {math.degrees(actual):.3f}° 超出安全范围 '
                          f'[{math.degrees(low):.2f}°, {math.degrees(high):.2f}°]，启动容差 {math.degrees(allowed):.3f}°，请核对从臂零位和姿态')
        elif excess > 0:
            warnings.append(f'{name} 从臂偏出边界 {math.degrees(excess):.3f}°（启动容差 {math.degrees(allowed):.3f}°），目标将限制在行程内')
        if gap > max_error:
            errors.append(f'{name} 主臂映射 {math.degrees(q):.2f}°，从臂 {math.degrees(actual):.2f}°，'
                          f'角差 {math.degrees(gap):.2f}° 超过 {math.degrees(max_error):.2f}°，请先对齐姿态')
    summary = f'六轴最大角差 {math.degrees(max(gaps)):.2f}°（{JOINT_NAMES[gaps.index(max(gaps))]}）'
    if errors:
        raise ValueError('；'.join([summary, *errors]))
    return '；'.join([summary, *warnings])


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


def validate_hold_config(config: dict) -> None:
    """打开设备前校验回零参数和六轴零位可达性。"""
    group = config['teleop']
    for name in ('hold_joint_tolerance_rad', 'hold_feedback_timeout_s', 'hold_gripper_tolerance', 'return_speed_rad_s',
                 'return_tolerance_rad', 'return_timeout_s', 'return_stall_s', 'return_settle_speed_rad_s'):
        value = group.get(name)
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            raise ValueError(f'teleop.{name} 必须为有限正数')
    frames = group.get('return_settle_frames')
    if type(frames) is not int or frames < 2:
        raise ValueError('teleop.return_settle_frames 必须是至少 2 帧的整数')
    if group['return_stall_s'] > group['return_timeout_s']:
        raise ValueError('teleop.return_stall_s 不得超过 return_timeout_s')
    limits = safety_limits(config)
    if not limits or any(not limits['lower'][i] <= 0 <= limits['upper'][i] for i in range(6)):
        raise ValueError('从臂六轴的安全范围必须包含机械零位')
    if group['return_tolerance_rad'] > min(limits['max_delta'][:6]):
        raise ValueError('teleop.return_tolerance_rad 不得超过关节安全单步上限')
    if group['hold_gripper_tolerance'] > limits['max_delta'][6]:
        raise ValueError('teleop.hold_gripper_tolerance 不得超过夹爪安全单步上限')
    startup_limit(config)
    follow_lead_limits(config)
    follow_rate(config)


class HoldControl:
    """沿用已使能从臂，捕获一次保持目标。只由会话的单一控制线程调用。"""

    def __init__(self, config: dict, follower, stop: threading.Event | None = None):
        validate_hold_config(config)
        self.follower = follower
        self.stop = stop
        self.settings = config['teleop']
        self.limits = safety_limits(config)
        self.boundary = self.settings['hold_joint_tolerance_rad']
        self.speed = self.settings['return_speed_rad_s']
        self.max_step = self.speed / follow_rate(config)
        self.target: list[float] | None = None
        self.started: float | None = None
        self.settled = 0

    def _observe(self) -> list[float]:
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError('已取消从臂保持或回零')
        before = time.monotonic()
        current = positions(self.follower.get_observation())
        if time.monotonic() - before >= self.settings['hold_feedback_timeout_s']:
            raise TimeoutError('从臂反馈超时，已停止保持或回零')
        for i, name in enumerate(JOINT_NAMES):
            motor = self.follower.motors.get(name)
            if motor is None or not motor.enabled:
                raise RuntimeError(f'{name} 未确认使能，请检查从臂状态')
            if i < 6 and not math.isfinite(motor.velocity):
                raise RuntimeError(f'{name} 从臂速度反馈无效')
            allowed = self.boundary if i < 6 else self.settings['hold_gripper_tolerance']
            excess = max(self.limits['lower'][i] - current[i], current[i] - self.limits['upper'][i])
            if excess > min(allowed, self.limits['max_delta'][i]):
                raise RuntimeError(f'{name} 从臂反馈超出允许范围，已停止保持或回零')
        return current

    def _send(self, target, current):
        if any(abs(q - goal) > delta for q, goal, delta in zip(current, target, self.limits['max_delta'])):
            raise RuntimeError('从臂偏离目标超过安全单步上限')
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError('已取消从臂保持或回零')
        action = {f'{k}.pos': v for k, v in zip(JOINT_NAMES, target)}
        self.follower.send_action(action, velocity_limit=self.speed)
        return target.copy()

    def capture(self) -> list[float]:
        if self.target is not None:
            raise RuntimeError('从臂已锁定保持目标')
        current = self._observe()
        # 零点附近的量化/标定误差只允许收敛至最近合法边界，不放宽下发限位。
        self.target = [min(max(q, lo), hi) for q, lo, hi in
                       zip(current, self.limits['lower'], self.limits['upper'])]
        return self._send(self.target, current)

    def step(self, returning: bool) -> tuple[list[float], bool]:
        if self.target is None:
            raise RuntimeError('请先捕获从臂保持目标')
        current = self._observe()
        if not returning:
            if self.started is not None:
                raise RuntimeError('回零中不能重新切换到保持')
            return self._send(self.target, current), False

        now = time.monotonic()
        errors = [abs(q) for q in current[:6]]
        if self.started is None:
            self.started = now
            self.best = errors.copy()
            self.progress_at = [now] * 6
        if now - self.started >= self.settings['return_timeout_s']:
            raise TimeoutError('从臂回零超时')
        tolerance = self.settings['return_tolerance_rad']
        for i, error in enumerate(errors):
            if error <= tolerance or self.best[i] - error >= tolerance:
                self.best[i] = error
                self.progress_at[i] = now
            elif now - self.progress_at[i] >= self.settings['return_stall_s']:
                raise RuntimeError(f'{JOINT_NAMES[i]} 回零停滞，请检查从臂和回程路径')
        # 仅用实测反馈判定到位。回程按每轴速度和单步上限收敛，夹爪目标不变。
        slow = all(abs(self.follower.motors[name].velocity) <= self.settings['return_settle_speed_rad_s']
                   for name in JOINT_NAMES[:6])
        self.settled = self.settled + 1 if slow and max(errors) <= tolerance else 0
        target = self.target.copy()
        for i, q in enumerate(current[:6]):
            step = min(self.max_step, self.limits['max_delta'][i])
            # 进入容差带后持续给零目标，由驱动级速度上限约束，避免小偏差被永久保留。
            goal = 0.0 if abs(q) <= tolerance else math.copysign(max(0.0, abs(q) - step), q)
            target[i] = min(max(goal, self.limits['lower'][i]), self.limits['upper'][i])
        return self._send(target, current), self.settled >= self.settings['return_settle_frames']


class LeaderLost(RuntimeError):
    """跟随期间主臂同步读超时或重试耗尽。"""


class TrackingConflict(RuntimeError):
    """反馈与上一指令之间已无同时满足两种限幅的目标。"""


def _follow_target(limits, caps, current, desired, previous, last_position, leader_delta, velocity):
    target = []
    for i, value in enumerate(desired):
        step = limits['max_delta'][i]
        lead = min(step, caps[i])
        if i < 6 and last_position is not None:
            # 只按从臂已完成的同向位移扩展，不按时间或主臂误差累加。
            moved = current[i] - last_position[i]
            prior = previous[i] - last_position[i]
            error = value - current[i]
            if (prior * moved > 0 and moved * error > 0 and velocity[i] * moved > 0
                    and leader_delta[i] * moved > 0):
                lead = min(caps[i], max(lead, abs(prior) + abs(moved)))
        lo = max(limits['lower'][i], current[i] - lead)
        hi = min(limits['upper'][i], current[i] + lead)
        if i < 6:
            lo = max(lo, previous[i] - step)
            hi = min(hi, previous[i] + step)
        if lo > hi and i < 6 and current[i] - caps[i] <= previous[i] <= current[i] + caps[i]:
            # 前一目标可能领先三个步长。反向或失去同向反馈时，每帧以最大允许步长撤回，
            # 避免瞬间跳过两步，或因两个区间暂不相交而中断正常跟随。
            retract = previous[i] - math.copysign(step, previous[i] - current[i])
            if (limits['lower'][i] <= retract <= limits['upper'][i]
                    and abs(retract - current[i]) < abs(previous[i] - current[i])):
                lo = hi = retract
        if lo > hi:
            raise TrackingConflict(f'{JOINT_NAMES[i]} 实测位置与上一指令偏差过大')
        target.append(min(max(value, lo), hi))
    return target


class AbsoluteFollow:
    """用校准后的主臂绝对角作为目标。启动采样仅用于检查、首帧限幅和跳变检测。"""

    def __init__(self, leader, follower, config: dict, rate: float):
        limits = safety_limits(config)
        threshold = startup_limit(config)
        self.reader = LeaderReader(config)
        if not limits:
            raise ValueError('遥操作需要完整的 DM safety 限位')
        self.leader = leader
        self.follower = follower
        self.limits = limits
        self.caps = follow_lead_limits(config)
        self.period = 1.0 / rate
        self.metrics: dict | None = None
        self.initial = positions(follower.get_observation())
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            self.start_leader = positions(self.reader.bounded_read(
                pool, leader.get_action, time.monotonic() + self.reader.timeout))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        check_alignment(self.start_leader, self.initial, limits, threshold)
        # 首帧的上一指令从最近合法位置开始，实际下发仍要核对从臂实测位置。
        for i in range(6):
            self.initial[i] = min(max(self.initial[i], limits['lower'][i]), limits['upper'][i])

    def run(self, stop: threading.Event, gripper: Callable[[], float] | None = None,
            duration: float | None = None, *, hold: threading.Event | None = None) -> Iterator[list[float]]:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='leader-read')
        try:
            yield from self._run(pool, stop, gripper, duration, hold)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _run(self, pool, stop, gripper, duration, hold):
        def interrupted():
            return stop.is_set() or (hold is not None and hold.is_set())

        deadline = time.monotonic() + duration if duration is not None else math.inf
        previous = self.start_leader
        last_command = self.initial.copy()
        window = time.monotonic()
        last_sample = None
        sample_time = 0.0
        distance = [0.0] * 6
        integrated = [0.0] * 6
        frames = 0
        clipped = [0] * 6
        travel = [0] * 6
        errors = [0.0] * 6
        speeds = [0.0] * 6
        retries = self.reader.retry_count
        read_ms = send_ms = 0.0
        while not interrupted() and time.monotonic() < deadline:
            started = time.monotonic()
            before_retries = self.reader.retry_count
            read_deadline = started + self.reader.timeout
            try:
                action = self.reader.bounded_read(pool, self.leader.get_action, read_deadline)
            except (LeaderReadFailure, OSError) as exc:
                if interrupted():
                    return
                raise LeaderLost(str(exc)) from exc
            if interrupted():
                return
            leader = positions(action)
            # 编码器跨圈或异常跳变不能当作反方向的大幅运动。
            if any(abs(q - prev) > math.pi for q, prev in zip(leader[:6], previous[:6])):
                raise ValueError('主臂角度跳变超过半圈，请核对主臂零位和编码器范围')
            leader_delta = [q - prev for q, prev in zip(leader[:6], previous[:6])]
            previous = leader
            current = positions(self.follower.get_observation())
            observed = time.monotonic()
            signed_speed = [self.follower.motors[name].velocity for name in JOINT_NAMES[:6]]
            velocity = [abs(v) for v in signed_speed]
            if not all(math.isfinite(v) for v in velocity):
                raise ValueError('从臂速度反馈无效，已停止跟随')
            desired = leader[:6]
            desired.append(gripper() if gripper is not None else leader[-1])
            fresh = (last_sample is not None and self.reader.retry_count == before_retries
                     and 0 < observed - last_sample[0] <= 2 * self.period)
            target = _follow_target(
                self.limits, self.caps, current, desired, last_command,
                last_sample[1] if fresh else None, leader_delta, signed_speed,
            )
            if interrupted() or time.monotonic() >= deadline:
                return
            if time.monotonic() >= read_deadline:
                raise TimeoutError('主从反馈超时，已丢弃过期目标并停止跟随')
            self.follower.send_action(
                {f'{k}.pos': v for k, v in zip(JOINT_NAMES, target)}, follow_previous=last_command,
            )
            last_command = target.copy()
            sent = time.monotonic()
            # 同一批反馈做两种独立测速，均用相邻采样的实际时间，避免用请求频率推算。
            if last_sample is not None:
                last_time, last_position, last_speed = last_sample
                dt = observed - last_time
                if dt > 0:
                    sample_time += dt
                    for i in range(6):
                        distance[i] += abs(current[i] - last_position[i])
                        integrated[i] += 0.5 * (last_speed[i] + velocity[i]) * dt
            last_sample = observed, current, velocity
            frames += 1
            read_ms += (observed - started) * 1000
            send_ms += (sent - observed) * 1000
            for i in range(6):
                goal = min(max(desired[i], self.limits['lower'][i]), self.limits['upper'][i])
                travel[i] += int(goal != desired[i])
                clipped[i] += int(abs(target[i] - goal) > 1e-9)
                errors[i] = max(errors[i], abs(goal - current[i]))
                speeds[i] = max(speeds[i], velocity[i])
            # 一秒发布一次不可变快照。复用本轮反馈，不为监控增加串口读写。
            if sent - window >= 1.0:
                self.metrics = {
                    'hz': round(frames / (sent - window), 1), 'frames': frames,
                    'read_ms': round(read_ms / frames, 2), 'send_ms': round(send_ms / frames, 2),
                    'retries': self.reader.retry_count - retries,
                    'step_clips': clipped, 'travel_clips': travel,
                    'peak_error_rad': [round(e, 4) for e in errors],
                    'peak_speed_rad_s': [round(v, 3) for v in speeds],
                    'position_mean_speed_rad_s': [round(d / sample_time, 3) for d in distance] if sample_time else None,
                    'feedback_mean_speed_rad_s': [round(d / sample_time, 3) for d in integrated] if sample_time else None,
                }
                window, frames, retries = sent, 0, self.reader.retry_count
                read_ms = send_ms = 0.0
                clipped, travel = [0] * 6, [0] * 6
                errors, speeds = [0.0] * 6, [0.0] * 6
                sample_time = 0.0
                distance, integrated = [0.0] * 6, [0.0] * 6
            yield target
            stop.wait(max(0.0, min(started + self.period, deadline) - time.monotonic()))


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
            follower.disconnect()
        finally:
            leader.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
