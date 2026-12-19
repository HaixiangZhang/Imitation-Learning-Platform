"""DM 从臂保持、手动回零和断开状态校验。设备由调用者持有。"""

import math
import threading
import time

from .motion_safety import JOINT_NAMES, follow_rate, positions, startup_limit
from .params import follow_lead_limits, safety_limits


def verify_disconnect(follower) -> None:
    """仅在通信已断开且各轴均确认失能时成功返回。"""
    if (follower.is_connected or getattr(follower, 'disable_failed', False)
            or getattr(getattr(follower, 'bus', None), 'is_open', False)
            or any(motor.enabled for motor in follower.motors.values())):
        raise RuntimeError('从臂未确认失能，请立即检查急停和设备状态')


def disable(follower) -> None:
    """由设备所属控制线程关闭驱动并核验结果。"""
    follower.disconnect()
    verify_disconnect(follower)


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
        self.best: list[float] = []
        self.progress_at: list[float] = []

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    def _observe(self) -> list[float]:
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError('已取消从臂保持或回零')
        before = self._now()
        current = positions(self.follower.get_observation())
        if self._now() - before >= self.settings['hold_feedback_timeout_s']:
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
        for name, q, goal, delta in zip(JOINT_NAMES, current, target, self.limits['max_delta']):
            if abs(q - goal) > delta:
                raise RuntimeError(f'{name} 当前={q:.8g}，目标={goal:.8g}，从臂偏离目标超过安全单步上限 {delta}')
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
        target = [min(max(q, lo), hi) for q, lo, hi in
                  zip(current, self.limits['lower'], self.limits['upper'])]
        self.target = self._send(target, current)
        return self.target.copy()

    def cancel_return(self) -> list[float]:
        """取消回程并从本帧实测重新保持，失败时禁止沿用回零前的旧目标。"""
        if self.target is None:
            raise RuntimeError('请先捕获从臂保持目标')
        self.target = None
        self.started = None
        self.best = []
        self.progress_at = []
        self.settled = 0
        return self.capture()

    def step(self, returning: bool, *, gripper_goal: float | None = None,
             step_cap: float | None = None) -> tuple[list[float], bool]:
        if self.target is None:
            raise RuntimeError('请先捕获从臂保持目标')
        current = self._observe()
        if not returning:
            if self.started is not None:
                raise RuntimeError('回零中不能重新切换到保持')
            return self._send(self.target, current), False

        now = self._now()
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
                raise RuntimeError(f'{JOINT_NAMES[i]} 回零停滞，当前={current[i]:.8g}，目标=0 rad，请检查从臂和回程路径')
        # 仅用实测反馈判定到位。回程按每轴速度和单步上限收敛，夹爪目标不变。
        slow = all(abs(self.follower.motors[name].velocity) <= self.settings['return_settle_speed_rad_s']
                   for name in JOINT_NAMES[:6])
        self.settled = self.settled + 1 if slow and max(errors) <= tolerance else 0
        target = self.target.copy()
        # 仅独立复位工具允许显式请求夹爪目标及更严格的单步限制。
        if gripper_goal is not None:
            if not self.limits['lower'][6] <= gripper_goal <= self.limits['upper'][6]:
                raise ValueError('夹爪复位目标越界')
            delta = self.limits['max_delta'][6] / 2
            target[6] = min(max(gripper_goal, current[6] - delta), current[6] + delta)
            if abs(current[6] - gripper_goal) > self.settings['hold_gripper_tolerance']:
                self.settled = 0
        if step_cap is not None and (not math.isfinite(step_cap) or step_cap <= 0):
            raise ValueError('回零步长必须为有限正数')
        for i, q in enumerate(current[:6]):
            step = min(self.max_step, self.limits['max_delta'][i])
            # 进入容差带后持续给零目标，由驱动级速度上限约束，避免小偏差被永久保留。
            goal = 0.0 if abs(q) <= tolerance else math.copysign(max(0.0, abs(q) - step), q)
            if step_cap is not None:
                goal = min(max(goal, q - step_cap), q + step_cap)
            target[i] = min(max(goal, self.limits['lower'][i]), self.limits['upper'][i])
        return self._send(target, current), self.settled >= self.settings['return_settle_frames']
