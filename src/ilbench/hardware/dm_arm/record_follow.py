"""在 LeRobot 的同帧 observation → teleop → send_action 顺序中复用绝对跟随。"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from types import SimpleNamespace

from ...runtime.safety import Safety
from .feedback import LeaderReader
from .following import follow_sample, follow_target
from .motion_safety import JOINT_NAMES, check_alignment, leader_change, startup_limit

active_follow: ContextVar[RecordFollow | None] = ContextVar('dm_record_follow', default=None)


class RecordFollow:
    def __init__(self, config):
        group = {'teleop': vars(config)}
        self.threshold = startup_limit(group)
        self.reader = LeaderReader(group)
        self.caps = config.record_caps
        if len(self.caps) != len(JOINT_NAMES) or not all(math.isfinite(x) and x > 0 for x in self.caps):
            raise ValueError('采集需要完整的七轴跟随限位')
        if not config.record_fps or not math.isfinite(config.record_fps) or config.record_fps <= 0:
            raise ValueError('采集帧率必须为有限正数')
        self.period = 1 / config.record_fps
        self.last_sample = None
        self.pending = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='record-leader')
        self.frame = None
        self.previous = None
        self.last_command = None
        self.deadline = 0.0

    def close(self) -> None:
        if active_follow.get() is self:
            active_follow.set(None)
        self.frame = None
        self.pool.shutdown(wait=False, cancel_futures=True)

    def action(self, leader) -> dict[str, float]:
        frame, self.frame = self.frame, None
        if frame is None:
            raise RuntimeError('主臂采集缺少本帧从臂反馈')
        sampled, robot, current = frame
        deadline = sampled + self.reader.timeout
        safety = robot.safety
        if safety is None or safety.lo.shape != (len(JOINT_NAMES),):
            raise RuntimeError('主臂采集需要完整的七轴安全限位')
        if self.previous is None and not leader.config.has_gripper:
            # 文件夹爪从实测开度开始，不能让启动前的 open 改变姿态。
            leader._gripper_cmd = current[-1]
        retries = self.reader.retry_count
        action = self.reader.bounded_read(self.pool, leader._mapped_action, deadline)
        desired = [float(action[f'{name}.pos']) for name in JOINT_NAMES]
        for i, name in enumerate(JOINT_NAMES):
            if not math.isfinite(current[i]) or not math.isfinite(desired[i]):
                raise ValueError(f'{name} 当前={current[i]}，目标={desired[i]}，采集反馈非有限值')
            if i < 6 and not math.isfinite(robot.motors[name].velocity):
                raise ValueError(f'{name} 当前={current[i]}，目标={desired[i]}，从臂速度反馈无效')

        limits = {'lower': safety.lo.copy(), 'upper': safety.hi.copy(), 'max_delta': safety.delta}
        if self.previous is None:
            check_alignment(desired, current, limits, self.threshold)
        # 驱动还会裁剪机械限位。提前取交集，让 LeRobot 记录的就是最终指令。
        for i, name in enumerate(JOINT_NAMES):
            if name in robot.JOINT_LIMITS or name == 'gripper':
                low, high = robot.JOINT_LIMITS.get(name, (0.0, 1.0))
                limits['lower'][i] = max(limits['lower'][i], low)
                limits['upper'][i] = min(limits['upper'][i], high)
        previous = self.last_command
        if previous is None:
            previous = [min(max(q, lo), hi) for q, lo, hi in zip(current, limits['lower'], limits['upper'])]
        delta = leader_change(desired, self.previous or desired)
        prior = follow_sample(self.last_sample, sampled, self.period, retries != self.reader.retry_count)
        velocity = [robot.motors[name].velocity for name in JOINT_NAMES[:6]]
        caps = [min(3 * step, cap) for step, cap in zip(safety.delta, self.caps)]
        caps[-1] = safety.delta[-1]
        target = follow_target(limits, caps, current, desired, previous, prior, delta, velocity)
        guard = Safety(SimpleNamespace(lower=safety.lo, upper=safety.hi, max_delta=caps))
        safety.check(target, [*previous[:6], current[6]])
        guard.check(target, current)
        self.deadline = deadline
        self.previous = desired
        self.pending = (robot, previous, guard, target, (sampled, current))
        return {f'{name}.pos': float(value) for name, value in zip(JOINT_NAMES, target)}

    def consume(self, robot, action):
        """只有本帧生成的原始目标可进入跟随分支，禁止复用或替换。"""
        pending, self.pending = self.pending, None
        if pending is None or pending[0] is not robot:
            raise RuntimeError('缺少本帧主从跟随目标')
        _, previous, guard, target, sample = pending
        for name, value in zip(JOINT_NAMES, target):
            if action.get(f'{name}.pos') != value:
                raise ValueError(f'{name} 采集目标被修改，当前目标={action.get(f"{name}.pos")}，预期目标={value}')
        return previous, guard, (target, sample)
