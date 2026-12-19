"""遥操作会话：主臂跟随与键盘步进，默认只读演练。

``execute=False`` 只维护会话状态、记录动作，不打开任何串口；驱动真机必须同时
``execute=True`` 和 ``confirm=True``。lerobot 设备延迟导入，模块导入不碰硬件。
"""

from __future__ import annotations

import logging
import math
import threading
import time

from ..config import load
from ..hardware.dm_arm.feedback import LeaderReader
from ..hardware.dm_arm.params import follow_lead_limits, preflight_ports, safety_limits
from ..hardware.dm_arm.following import AbsoluteFollow, LeaderLost, TrackingConflict
from ..hardware.dm_arm.homing import HoldControl, disable, validate_hold_config
from ..hardware.dm_arm.motion_safety import JOINT_NAMES, follow_rate, positions
from ..hardware.dm_arm.teleop import preflight_mapping

logger = logging.getLogger(__name__)

MODES = ('leader', 'keyboard', 'hybrid')
# 6 个关节 + 1 个夹爪，与 MOTOR_LAYOUT / safety 限位顺序一致。
ACTION_DIM = len(JOINT_NAMES)
STOP_TIMEOUT = 5.0


def without_leader_gripper(config):
    from ..config import wrap

    # 会话内覆盖，不改动共享配置或下次普通跟随。
    return wrap({**config, 'teleoperator': {
        **config.teleoperator, 'args': {**config.teleoperator.args, 'has_gripper': False},
    }})


def _open_follower(config):
    from ..hardware.dm_arm.robot import DMFollower
    from ..hardware.dm_arm.runtime import follower_config

    follower = DMFollower(follower_config(config, with_cameras=False), follow_limits=follow_lead_limits(config))
    follower.connect()
    return follower


def _open_leader(config):
    from ..hardware.dm_arm.runtime import leader_config
    from ..hardware.dm_arm.teleoperator import DMLeader

    settings = leader_config(config)
    # 服务进程没有 TTY，键盘夹爪监听会占住 stdin。
    settings.keyboard_gripper = False
    leader = DMLeader(settings)
    leader.connect(reader=LeaderReader(config))
    return leader


def _action_dict(values: list[float]) -> dict[str, float]:
    return {f'{name}.pos': value for name, value in zip(JOINT_NAMES, values)}


class TeleopSession:
    """一次遥操作会话：状态、后台主臂跟随线程和键盘步进。"""

    def __init__(self, config=None):
        self._config = config
        self._reload_on_start = config is None
        self._lock = threading.RLock()
        self._phase_changed = threading.Condition(self._lock)
        self._hold = threading.Event()
        self._cancel_return = False
        self.return_generation = 0
        self.phase = 'idle'
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._follower = None
        self._leader = None
        self._limits: dict[str, list[float]] = {}
        self._current = [0.0] * ACTION_DIM
        self.active = False
        self.mode: str | None = None
        self.execute = False
        self.started_at: float | None = None
        self.last_action: list[float] | None = None
        self.last_error: str | None = None
        self.disable_error: str | None = None
        self.follow_metrics: dict | None = None

    def settings(self):
        """``configs/teleop/default.yaml`` 组；首次使用时按默认组加载配置。"""
        if self._config is None:
            self._config = load([])
        group = self._config.get('teleop') or {}
        if not group:
            raise ValueError('teleop config group is missing; check configs/teleop/default.yaml')
        return group

    def start(
        self,
        mode: str | None = None,
        execute: bool | None = None,
        confirm: bool = False,
    ) -> dict:
        if confirm is not True:
            raise ValueError('遥操作会驱动真实机械臂，必须 confirm=true 显式确认')
        with self._lock:
            if self.active:
                raise ValueError('teleop session is already active; call stop first')
            if self._reload_on_start:
                self._config = load([])
            group = self.settings()
            mode = mode or group.get('mode')
            if mode not in MODES:
                raise ValueError(f'unknown teleop mode {mode!r}, expected one of {", ".join(MODES)}')
            if execute is None:
                execute = group.get('execute', False)
            if not isinstance(execute, bool):
                raise ValueError('teleop.execute must be a boolean')
            rate = follow_rate(self._config) if mode != 'keyboard' else None
            for field in ('max_delta', 'step'):
                value = float(group[field])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f'teleop.{field} must be finite and positive')
            self._limits = safety_limits(self._config)
            if not self._limits:
                raise ValueError('遥操作需要完整的 DM safety 限位')
            self._hold = threading.Event()
            self._cancel_return = False
            self.return_generation = 0
            self.phase = 'keyboard' if mode == 'keyboard' else 'following'
            self.mode = mode
            self._gripper_target = 0.0
            self.execute = bool(execute)
            self.started_at = time.time()
            self.last_action = None
            self.follow_metrics = None
            self.last_error = None
            self.disable_error = None
            self._current = [0.0] * ACTION_DIM
            self._stop_event = threading.Event()
            if not self.execute:
                self.active = True
                logger.info('teleop session started in dry-run: mode=%s', mode)
                return self.status()
            try:
                self._open_hardware(rate)
                self.active = True
            except Exception as exc:
                self.last_error = str(exc)
                self.stop()
                raise
            return self.status()

    def _open_hardware(self, rate) -> None:
        config = self._config
        port_follower = (config.robot.get('args') or {}).get('port')
        port_leader = (config.teleoperator.get('args') or {}).get('port')
        if self.mode in ('leader', 'hybrid'):
            preflight_ports(config)
            if self.mode == 'hybrid':
                config = without_leader_gripper(config)
            validate_hold_config(config)
            reader = LeaderReader(config)
            preflight_mapping(config)
            self._leader = _open_leader(config)
            # 先验证主臂读数，避免主臂离线时从臂仍使能并回零。
            positions(reader.read(self._leader.get_action))
        else:
            preflight_ports(config, sides=('robot',))
        self._follower = _open_follower(config)
        if self.mode == 'keyboard':
            self._current = positions(self._follower.get_observation())
            return
        follow = AbsoluteFollow(self._leader, self._follower, config, rate)
        self._current = follow.initial.copy()
        self._gripper_target = self._current[-1]
        logger.info('absolute follow: mode=%s follower=%s leader=%s requested_hz=%s',
                    self.mode, port_follower, port_leader, rate)
        self._thread = threading.Thread(
            target=self._follow, args=(follow, self._stop_event, self._hold), name='teleop-follow', daemon=True,
        )
        self._thread.start()

    def _follow(self, follow: AbsoluteFollow, stop: threading.Event, hold: threading.Event) -> None:
        gripper = (lambda: self._gripper_target) if self.mode == 'hybrid' else None
        try:
            try:
                for target in follow.run(stop, gripper, hold=hold):
                    with self._lock:
                        self._current = self.last_action = target
                        self.follow_metrics = follow.metrics
            except TrackingConflict as exc:
                hold.set()
                self.last_error = f'跟随目标异常，已解除跟随：{exc}'
                logger.warning('%s', self.last_error)
            except LeaderLost as exc:
                hold.set()
                self.last_error = f'主臂通信中断，已解除跟随：{exc}'
                logger.warning('%s', self.last_error)
            if hold.is_set() and not stop.is_set():
                self._maintain_position(follow, stop)
        except Exception as exc:
            if not stop.is_set():
                logger.exception('teleop control failed')
                self.last_error = f'从臂控制已停止，正在尝试失能：{exc}'
        finally:
            stop.set()
            self._release()

    def _maintain_position(self, follow: AbsoluteFollow, stop: threading.Event) -> None:
        # 跟随生成器已经退出。仅此线程操作从臂，回零期间也不再读取主臂。
        control = HoldControl(self._config, self._follower, stop=stop)
        fixed = control.capture()
        with self._phase_changed:
            if stop.is_set():
                return
            self._current = self.last_action = fixed
            self.phase = 'holding'
            self._phase_changed.notify_all()
        while not stop.wait(follow.period):
            with self._lock:
                returning = self.phase == 'returning'
                cancel = self._cancel_return
            if cancel:
                fixed = control.cancel_return()
                with self._phase_changed:
                    if stop.is_set():
                        return
                    self._current = self.last_action = fixed
                    self.return_generation += 1
                    self._cancel_return = False
                    self.phase = 'holding'
                    self._phase_changed.notify_all()
                continue
            target, reached = control.step(returning)
            with self._lock:
                if stop.is_set():
                    return
                self._current = self.last_action = target
                if returning and reached and not self._cancel_return:
                    stop.set()
                    logger.info('teleop zero position verified; disabling follower')
                    return

    def hold(self) -> dict:
        """请求控制线程解除映射，等它成功发送定位目标后再确认。"""
        with self._phase_changed:
            if not self.active or not self.execute or self._stop_event.is_set() or self.phase != 'following':
                raise ValueError('只有真机主臂跟随期间可解除映射')
            request = self._hold
            request.set()
            self._phase_changed.wait_for(
                lambda: self.phase != 'following' or self._hold is not request, timeout=STOP_TIMEOUT,
            )
            if self._hold is not request or self.phase != 'holding' or self._stop_event.is_set():
                raise ValueError('未确认从臂保持，请检查会话状态和设备反馈')
            return self.status()

    def return_zero(self, confirm: bool, started_at: float, generation: int = 0) -> dict:
        """确认只对这一轮已保持的真机会话有效。"""
        with self._lock:
            if confirm is not True or self.started_at != started_at or generation != self.return_generation:
                raise ValueError('请刷新会话并重新确认回零路径安全')
            if not self.active or not self.execute or self._stop_event.is_set() or self.phase != 'holding':
                raise ValueError('仅在真机已解除跟随并保持时允许回零')
            self.phase = 'returning'
            return self.status()

    def cancel_return(self, started_at: float, generation: int = 0) -> dict:
        """仅请求控制线程重新捕获实测位置，HTTP 线程不操作硬件。"""
        with self._phase_changed:
            if (not self.active or not self.execute or self.phase != 'returning'
                    or self._stop_event.is_set() or self.started_at != started_at
                    or generation != self.return_generation):
                raise ValueError('回零状态已变化，请刷新会话')
            self._cancel_return = True
            self._phase_changed.wait_for(
                lambda: self.phase != 'returning' or self.started_at != started_at
                or generation != self.return_generation, timeout=STOP_TIMEOUT,
            )
            if self.phase != 'holding' or self.started_at != started_at or self._stop_event.is_set():
                raise ValueError('未确认从臂重新保持，请检查现场和设备反馈')
            return self.status()

    def _clip(self, targets: list[float]) -> list[float]:
        """按 ``teleop.max_delta``、``safety.max_delta`` 和关节上下限裁剪。"""
        step = float(self.settings()['max_delta'])
        if step <= 0:
            raise ValueError('teleop.max_delta must be positive')
        lower = self._limits.get('lower') or [-math.inf] * ACTION_DIM
        upper = self._limits.get('upper') or [math.inf] * ACTION_DIM
        safety_delta = self._limits.get('max_delta') or [math.inf] * ACTION_DIM
        result = []
        for index, target in enumerate(targets):
            current = self._current[index]
            limit = min(step, float(safety_delta[index]))
            delta = min(max(float(target) - current, -limit), limit)
            result.append(min(max(current + delta, float(lower[index])), float(upper[index])))
        return result

    def step(self, joints: dict[int, float]) -> list[float]:
        with self._lock:
            if not self.active or self._stop_event.is_set():
                raise ValueError('teleop session is not active; call start first')
            if self._hold.is_set():
                raise ValueError('已解除跟随，保持和回零期间禁止步进')
            if self.mode == 'hybrid':
                if list(map(str, joints)) != ['6']:
                    raise ValueError('自定义模式仅允许键盘控制夹爪（索引 6）')
                delta = float(next(iter(joints.values())))
                if not math.isfinite(delta):
                    raise ValueError('夹爪增量必须为有限值')
                step = float(self.settings()['step'])
                desired = self._current.copy()
                desired[-1] = self._gripper_target + max(-step, min(step, delta))
                # 真机仅更新目标，统一由跟随线程发送，防止两处并发控制。
                self._gripper_target = self._clip(desired)[-1]
                desired[-1] = self._gripper_target
                if not self.execute:
                    self._current = desired
                    self.last_action = desired
                return desired
            if self.mode != 'keyboard':
                raise ValueError(f'teleop step requires keyboard mode, current mode={self.mode}')
            increments = [0.0] * ACTION_DIM
            for key, delta in joints.items():
                try:
                    index = int(key)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f'invalid joint index {key!r}, expected integer 0..{ACTION_DIM - 1}') from exc
                if not 0 <= index < ACTION_DIM:
                    raise ValueError(f'invalid joint index {index}, expected integer 0..{ACTION_DIM - 1}')
                value = float(delta)
                if not math.isfinite(value):
                    raise ValueError(f'joint {index} delta must be a finite number')
                increments[index] += value
            try:
                if self._follower is not None:
                    self._current = positions(self._follower.get_observation())
                action = self._clip([q + dq for q, dq in zip(self._current, increments)])
                if self._follower is not None:
                    self._follower.send_action(_action_dict(action))
            except Exception as exc:
                self.last_error = f'键盘步进失败，已停止：{exc}'
                self.stop()
                raise ValueError(self.last_error) from exc
            self._current = action
            self.last_action = action
            return action

    def stop(self) -> dict:
        with self._lock:
            if self._stop_event.is_set():
                return self.status()
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            # 线程退出时统一释放，避免等待超时后与正在执行的驱动调用并发断开。
            if thread is not threading.current_thread():
                thread.join(timeout=STOP_TIMEOUT)
                if thread.is_alive():
                    raise ValueError('尚未确认从臂失能，请检查现场并按需使用硬件急停')
        else:
            self._release()
        return self.status()

    def _release(self) -> None:
        with self._lock:
            follower, leader = self._follower, self._leader
            self._follower = self._leader = None
        for device, label in ((follower, '从臂'), (leader, '主臂')):
            if device is None:
                continue
            try:
                if device is follower:
                    disable(device)
                else:
                    device.disconnect()
            except Exception as exc:
                logger.exception('failed to release %s', label)
                detail = f'{label}断开失败：{exc}'
                if device is follower:
                    self.disable_error = detail
                self.last_error = f'{self.last_error}。{detail}' if self.last_error else detail
        with self._phase_changed:
            self._thread = None
            self.phase = 'idle'
            self.mode = None
            self.execute = False
            self.started_at = None
            self.active = False
            self._phase_changed.notify_all()

    def status(self) -> dict:
        with self._lock:
            return {
                'active': self.active,
                'phase': self.phase,
                'return_generation': self.return_generation,
                'mode': self.mode,
                'started_at': self.started_at,
                'execute': self.execute,
                'step': self.step_size(),
                'last_action': self.last_action,
                'last_error': self.last_error,
                'disable_error': self.disable_error,
                'follow_metrics': self.follow_metrics,
            }

    def step_size(self) -> float:
        """键盘遥操作的单步增量，来自 `teleop.step`，前端不再硬编码。"""
        try:
            value = float(self.settings().get('step', 0.02))
        except (ValueError, TypeError):
            return 0.02
        return value if value > 0 else 0.02
