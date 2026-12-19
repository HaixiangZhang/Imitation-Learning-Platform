"""DM 主臂绝对跟随。环境准备与采集共用逐帧限幅及连续采样判定。"""

import math
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

from .feedback import LeaderReader, LeaderReadFailure
from .motion_safety import JOINT_NAMES, check_alignment, leader_change, positions, startup_limit
from .params import follow_lead_limits, safety_limits


class LeaderLost(RuntimeError):
    """跟随期间主臂同步读超时或重试耗尽。"""


class TrackingConflict(RuntimeError):
    """反馈与上一指令之间已无同时满足两种限幅的目标。"""


def follow_sample(last_sample: tuple | None, observed: float, period: float, retried: bool) -> list[float] | None:
    """仅连续且未重试的两帧可用于判断同向运动。"""
    if last_sample is not None and not retried and 0 < observed - last_sample[0] <= 2 * period:
        return last_sample[1]
    return None


def follow_target(limits: dict, caps: list[float], current: list[float], desired: list[float],
                  previous: list[float], last_position: list[float] | None,
                  leader_delta: list[float], velocity: list[float]) -> list[float]:
    """取行程、实测允许距离与相邻目标步长的交集，夹爪始终相对实测限幅。"""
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
            raise TrackingConflict(
                f'{JOINT_NAMES[i]} 当前={current[i]:.8g}，目标={value:.8g}，上一指令={previous[i]:.8g}，'
                f'范围=[{limits["lower"][i]}, {limits["upper"][i]}]，max_delta={step}，允许提前量={lead}，'
                '实测位置与上一指令偏差过大'
            )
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
                pool, leader.get_action, self._now() + self.reader.timeout))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        check_alignment(self.start_leader, self.initial, limits, threshold)
        # 首帧的上一指令从最近合法位置开始，实际下发仍要核对从臂实测位置。
        for i in range(6):
            self.initial[i] = min(max(self.initial[i], limits['lower'][i]), limits['upper'][i])

    @staticmethod
    def _now() -> float:
        return time.monotonic()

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

        deadline = self._now() + duration if duration is not None else math.inf
        previous = self.start_leader
        last_command = self.initial.copy()
        window = self._now()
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
        while not interrupted() and self._now() < deadline:
            started = self._now()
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
            leader_delta = leader_change(leader, previous)
            previous = leader
            current = positions(self.follower.get_observation())
            observed = self._now()
            signed_speed = [self.follower.motors[name].velocity for name in JOINT_NAMES[:6]]
            velocity = [abs(v) for v in signed_speed]
            if not all(math.isfinite(v) for v in velocity):
                raise ValueError('从臂速度反馈无效，已停止跟随')
            desired = leader[:6]
            desired.append(gripper() if gripper is not None else leader[-1])
            prior = follow_sample(last_sample, observed, self.period, self.reader.retry_count != before_retries)
            target = follow_target(
                self.limits, self.caps, current, desired, last_command,
                prior, leader_delta, signed_speed,
            )
            if interrupted() or self._now() >= deadline:
                return
            if self._now() >= read_deadline:
                raise TimeoutError('主从反馈超时，已丢弃过期目标并停止跟随')
            self.follower.send_action(
                {f'{k}.pos': v for k, v in zip(JOINT_NAMES, target)}, follow_previous=last_command,
            )
            last_command = target.copy()
            sent = self._now()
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
            stop.wait(max(0.0, min(started + self.period, deadline) - self._now()))
