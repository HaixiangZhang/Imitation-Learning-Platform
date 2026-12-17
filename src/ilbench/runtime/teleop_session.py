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
from ..hardware.dm_arm.params import preflight_ports, safety_limits

logger = logging.getLogger(__name__)

MODES = ('leader', 'keyboard', 'hybrid')
# 6 个关节 + 1 个夹爪，与 MOTOR_LAYOUT / safety 限位顺序一致。
ACTION_DIM = 7
JOINT_NAMES = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')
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

    follower = DMFollower(follower_config(config, with_cameras=False))
    follower.connect()
    return follower


def _open_leader(config):
    from ..hardware.dm_arm.runtime import leader_config
    from ..hardware.dm_arm.teleoperator import DMLeader

    settings = leader_config(config)
    # 服务进程没有 TTY，键盘夹爪监听会占住 stdin。
    settings.keyboard_gripper = False
    leader = DMLeader(settings)
    leader.connect()
    return leader


def _positions(observation: dict) -> list[float]:
    values = [float(observation[f'{name}.pos']) for name in JOINT_NAMES]
    if not all(math.isfinite(value) for value in values):
        raise ValueError('遥操作关节读数非有限数值，请检查主从臂反馈')
    return values


def _action_dict(values: list[float]) -> dict[str, float]:
    return {f'{name}.pos': value for name, value in zip(JOINT_NAMES, values)}


class TeleopSession:
    """一次遥操作会话：状态、后台主臂跟随线程和键盘步进。"""

    def __init__(self, config=None):
        self._config = config
        self._reload_on_start = config is None
        self._lock = threading.RLock()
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
            for field in ('rate_hz', 'max_delta', 'step'):
                value = float(group[field])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f'teleop.{field} must be finite and positive')
            self._limits = safety_limits(self._config)
            if not self._limits:
                raise ValueError('遥操作需要完整的 DM safety 限位')
            self.mode = mode
            self._gripper_target = 0.0
            self.execute = bool(execute)
            self.started_at = time.time()
            self.last_action = None
            self.last_error = None
            self._current = [0.0] * ACTION_DIM
            self._stop_event = threading.Event()
            if not self.execute:
                self.active = True
                logger.info('teleop session started in dry-run: mode=%s', mode)
                return self.status()
            try:
                self._open_hardware(group)
                self.active = True
            except Exception as exc:
                self.last_error = str(exc)
                self.stop()
                raise
            return self.status()

    def _open_hardware(self, group) -> None:
        config = self._config
        port_follower = (config.robot.get('args') or {}).get('port')
        port_leader = (config.teleoperator.get('args') or {}).get('port')
        if self.mode in ('leader', 'hybrid'):
            preflight_ports(config)
            if self.mode == 'hybrid':
                config = without_leader_gripper(config)
            self._leader = _open_leader(config)
            # 先验证主臂读数，避免主臂离线时从臂仍使能并回零。
            _positions(self._leader.get_action())
        else:
            preflight_ports(config, sides=('robot',))
        self._follower = _open_follower(config)
        self._current = _positions(self._follower.get_observation())
        self._gripper_target = self._current[-1]
        rate = float(group['rate_hz'])
        logger.info(
            'teleop session driving hardware: mode=%s follower=%s leader=%s safety=%s',
            self.mode,
            port_follower,
            port_leader if self.mode in ('leader', 'hybrid') else None,
            self._limits or '未配置 safety 限位',
        )
        if self.mode == 'keyboard':
            return
        self._thread = threading.Thread(
            target=self._follow,
            args=(rate, self._stop_event),
            name='teleop-follow',
            daemon=True,
        )
        self._thread.start()

    def _follow(self, rate_hz: float, stop_event: threading.Event) -> None:
        period = 1.0 / rate_hz
        while not stop_event.is_set():
            started = time.monotonic()
            try:
                action = self._leader.get_action()
                with self._lock:
                    if stop_event.is_set():
                        return
                    self._current = _positions(self._follower.get_observation())
                    desired = _positions(action)
                    if self.mode == 'hybrid':
                        desired[-1] = self._gripper_target
                    target = self._clip(desired)
                    self._follower.send_action(_action_dict(target))
                    self._current = target
                    self.last_action = target
            except Exception as exc:
                if stop_event.is_set():
                    return
                logger.exception('teleop follow step failed')
                self.last_error = f'主臂跟随失败，已停止：{exc}'
                self.stop()
                return
            stop_event.wait(max(0.0, period - (time.monotonic() - started)))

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
                    self._current = _positions(self._follower.get_observation())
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
            self._thread = None
            follower, leader = self._follower, self._leader
            self._follower = None
            self._leader = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=STOP_TIMEOUT)
        for device, label in ((follower, '从臂'), (leader, '主臂')):
            if device is None:
                continue
            try:
                device.disconnect()
            except Exception as exc:
                logger.exception('failed to release %s', label)
                self.last_error = f'{label}断开失败：{exc}'
        with self._lock:
            self.mode = None
            self.execute = False
            self.started_at = None
            self.active = False
            return self.status()

    def status(self) -> dict:
        return {
            'active': self.active,
            'mode': self.mode,
            'started_at': self.started_at,
            'execute': self.execute,
            'step': self.step_size(),
            'last_action': self.last_action,
            'last_error': self.last_error,
        }

    def step_size(self) -> float:
        """键盘遥操作的单步增量，来自 `teleop.step`，前端不再硬编码。"""
        try:
            value = float(self.settings().get('step', 0.02))
        except (ValueError, TypeError):
            return 0.02
        return value if value > 0 else 0.02
