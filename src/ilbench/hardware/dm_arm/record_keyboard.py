"""LeRobot 依次调用从臂 get_observation 和遥操作器 get_action，每帧只消费一次反馈。"""

from __future__ import annotations

from contextvars import ContextVar
import json
import os
from pathlib import Path
import time

import numpy as np
from lerobot.teleoperators import Teleoperator
from lerobot.utils.errors import DeviceAlreadyConnectedError, DeviceNotConnectedError

from ...paths import resolve_path
from ...runtime.safety import Safety
from .config import DMKeyboardConfig
from .params import ACTION_DIM

active_keyboard: ContextVar[DMKeyboard | None] = ContextVar("dm_record_keyboard", default=None)
MAX_AGE_S = 0.5


def read_command(path: Path, previous: tuple[int, int, int] | None) -> tuple[tuple[int, int, int], str, float] | None:
    """从同一文件描述符读取版本与指令，避免 Web 原子替换时重复执行。"""
    try:
        with path.open() as stream:
            stat = os.fstat(stream.fileno())
            state = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if state == previous:
                return None
            return state, stream.read().strip(), stat.st_mtime
    except FileNotFoundError:
        return None


class DMKeyboard(Teleoperator):
    config_class = DMKeyboardConfig
    name = "ilbench_dm_keyboard"

    def __init__(self, config: DMKeyboardConfig):
        super().__init__(config)
        self.config = config
        self.path = resolve_path(config.gripper_command_file)
        self.frame: tuple[float, np.ndarray, Safety | None] | None = None
        self._target: np.ndarray | None = None
        self._state = None

    @property
    def action_features(self) -> dict[str, type]:
        from .robot import JOINT_NAMES

        return {f"{name}.pos": float for name in JOINT_NAMES}

    @property
    def feedback_features(self) -> dict:
        return {}

    @property
    def is_connected(self) -> bool:
        return active_keyboard.get() is self

    @property
    def is_calibrated(self) -> bool:
        return True

    def calibrate(self) -> None:
        pass

    def configure(self) -> None:
        pass

    def send_feedback(self, feedback: dict) -> None:
        raise NotImplementedError("键盘不支持力反馈")

    def connect(self, calibrate: bool = False) -> None:
        if active_keyboard.get() is not None:
            raise DeviceAlreadyConnectedError("已有键盘采集会话")
        self._read_command()  # 丢弃启动前写入的指令，包括初始化的 open。
        self._last_time = time.time()
        active_keyboard.set(self)

    def disconnect(self) -> None:
        if self.is_connected:
            active_keyboard.set(None)
        self.frame = self._target = None

    def _read_command(self) -> tuple[str, float] | None:
        message = read_command(self.path, self._state)
        if message is None:
            return None
        self._state, text, stamp = message
        return text, stamp

    def _step(self, gripper: float) -> tuple[int, int] | None:
        command = self._read_command()
        if command is None:
            return None
        text, stamp = command
        if text in ("open", "close", "toggle"):
            if not 0 <= time.time() - stamp <= MAX_AGE_S:
                return None
            direction = -1 if text == "open" or (text == "toggle" and gripper >= 0.5) else 1
            return ACTION_DIM - 1, direction
        try:
            data = json.loads(text)
            joint, direction, stamp = data["joint"], data["direction"], data["time"]
        except (ValueError, KeyError, TypeError):
            return None
        if (type(joint) is not int or not 0 <= joint < ACTION_DIM
                or type(direction) is not int or direction not in (-1, 1)
                or type(stamp) not in (float, int)
                or not self._last_time < stamp <= time.time() <= stamp + MAX_AGE_S):
            return None
        self._last_time = stamp
        return joint, direction

    def get_action(self) -> dict[str, float]:
        if not self.is_connected:
            raise DeviceNotConnectedError("键盘采集尚未连接")
        frame, self.frame = self.frame, None
        if frame is None or time.monotonic() - frame[0] > MAX_AGE_S:
            raise RuntimeError("键盘采集缺少本帧从臂反馈或反馈超时")
        _, current, safety = frame
        if safety is None or current.shape != (ACTION_DIM,):
            raise RuntimeError("键盘采集需要完整的七轴反馈和安全限位")
        if not np.isfinite(current).all():
            try:
                safety.check(current if self._target is None else self._target, current)
            except ValueError as exc:
                raise RuntimeError(f"键盘采集需要完整的七轴反馈和安全限位，{exc}") from exc
        if self._target is None:
            self._target = current.copy()
        command = self._step(self._target[-1])
        if command is not None:
            joint, direction = command
            step = min(self.config.step, self.config.max_delta, safety.delta[joint])
            goal = current[joint] + direction * step
            self._target[joint] = np.clip(goal, safety.lo[joint], safety.hi[joint])
        from .robot import DMFollower, JOINT_NAMES

        for name, (low, high) in DMFollower.JOINT_LIMITS.items():
            i = JOINT_NAMES.index(name)
            self._target[i] = np.clip(self._target[i], low, high)
        self._target[-1] = np.clip(self._target[-1], 0.0, 1.0)
        safety.check(self._target, current)
        return dict(zip(self.action_features, self._target.tolist()))
