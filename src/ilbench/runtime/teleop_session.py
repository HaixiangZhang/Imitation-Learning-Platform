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

MODES = ('leader', 'keyboard')
# 6 个关节 + 1 个夹爪，与 MOTOR_LAYOUT / safety 限位顺序一致。
ACTION_DIM = 7
JOINT_NAMES = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')
STOP_TIMEOUT = 5.0
ERROR_LOG_INTERVAL = 1.0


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
    return [float(observation[f'{name}.pos']) for name in JOINT_NAMES]


def _action_dict(values: list[float]) -> dict[str, float]:
    return {f'{name}.pos': value for name, value in zip(JOINT_NAMES, values)}


class TeleopSession:
    """一次遥操作会话：状态、后台主臂跟随线程和键盘步进。"""

    def __init__(self, config=None):
        self._config = config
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
        group = self.settings()
        mode = mode or group.get('mode')
        if mode not in MODES:
            raise ValueError(f'unknown teleop mode {mode!r}, expected one of {", ".join(MODES)}')
        # 调用方不传 execute 时用 teleop.execute 的控制台默认值（默认 false = 演练）。
        if execute is None:
            execute = bool(group.get('execute', False))
        with self._lock:
            if self.active:
                raise ValueError('teleop session is already active; call stop first')
            self.active = True
            self.mode = mode
            self.execute = bool(execute)
            self.started_at = time.time()
            self.last_action = None
            self.last_error = None
            # dry-run 也读配置限位，保证键盘步进同样受 safety 约束。
            self._limits = safety_limits(self._config)
            self._current = [0.0] * ACTION_DIM
            self._stop_event = threading.Event()
            if not self.execute:
                logger.info('teleop session started in dry-run: mode=%s', mode)
                return self.status()
            try:
                self._open_hardware(group)
            except Exception as exc:
                self.last_error = str(exc)
                self.stop()
                raise
            return self.status()

    def _open_hardware(self, group) -> None:
        config = self._config
        port_follower = (config.robot.get('args') or {}).get('port')
        port_leader = (config.teleoperator.get('args') or {}).get('port')
        preflight_ports(config)
        self._follower = _open_follower(config)
        self._current = _positions(self._follower.get_observation())
        rate = float(group['rate_hz'])
        if rate <= 0:
            raise ValueError('teleop.rate_hz must be positive')
        logger.info(
            'teleop session driving hardware: mode=%s follower=%s leader=%s safety=%s',
            self.mode,
            port_follower,
            port_leader if self.mode == 'leader' else None,
            self._limits or '未配置 safety 限位',
        )
        if self.mode != 'leader':
            return
        self._leader = _open_leader(config)
        self._thread = threading.Thread(
            target=self._follow,
            args=(rate,),
            name='teleop-follow',
            daemon=True,
        )
        self._thread.start()

    def _follow(self, rate_hz: float) -> None:
        period = 1.0 / rate_hz
        last_logged = 0.0
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                self._follow_once()
            except Exception as exc:
                self.last_error = str(exc)
                if started - last_logged >= ERROR_LOG_INTERVAL:
                    logger.exception('teleop follow step failed')
                    last_logged = started
            remaining = period - (time.monotonic() - started)
            if remaining > 0:
                self._stop_event.wait(remaining)

    def _follow_once(self) -> None:
        action = self._leader.get_action()
        target = self._clip(_positions(action))
        self._follower.send_action(_action_dict(target))
        self._current = target
        self.last_action = target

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
            if not self.active:
                raise ValueError('teleop session is not active; call start first')
            if self.mode != 'keyboard':
                raise ValueError(f'teleop step requires keyboard mode, current mode={self.mode}')
            targets = list(self._current)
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
                targets[index] += value
            action = self._clip(targets)
            if self._follower is not None:
                self._follower.send_action(_action_dict(action))
            self._current = action
            self.last_action = action
            return action

    def stop(self) -> dict:
        with self._lock:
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
        self.active = False
        self.mode = None
        self.execute = False
        self.started_at = None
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
