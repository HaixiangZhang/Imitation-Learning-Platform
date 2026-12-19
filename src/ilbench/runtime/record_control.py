"""采集线程独占从臂。解除跟随后不再返回 LeRobot 的录制循环。"""

from __future__ import annotations

import json
from pathlib import Path
import secrets
import sys
import time

from ..hardware.dm_arm.homing import HoldControl, disable, verify_disconnect
from ..hardware.dm_arm.motion_safety import follow_rate


class RecordStopped(BaseException):
    """主动失能或回零结束，穿过 LeRobot 内部的普通异常处理。"""


class _Disable(BaseException):
    """保持控制递归调用从臂时也能在发送前中断。"""


class RecordControl:
    def __init__(self, folder: Path, config: dict):
        self.folder = folder
        self.config = config
        self.phase = None
        self.token = None
        self._controlling = False
        self._closing = False
        self._disable_requested = False

    @property
    def busy(self) -> bool:
        return self._controlling or self._closing

    def request_disable(self) -> None:
        """供信号处理器置位，设备操作留给采集线程的检查点。"""
        self._disable_requested = True

    def _publish(self, phase: str, error: str | None = None) -> None:
        token = secrets.token_hex(16)
        state = {"phase": phase, "token": token}
        if error is not None:
            state["error"] = error
        tmp = self.folder / f".control_state.{token}.tmp"
        try:
            tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.folder / "control_state.json")
        finally:
            tmp.unlink(missing_ok=True)
        self.phase, self.token = phase, token

    def _command(self) -> str | None:
        if self._disable_requested or (self.folder / "disable").exists():
            raise _Disable
        try:
            text = (self.folder / "control.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        request = json.loads(text)
        if not isinstance(request, dict):
            raise ValueError("采集控制命令格式无效")
        if request.get("action") == "disable":
            raise _Disable
        if self.token is not None and request.get("token") == self.token:
            return request.get("action")
        return None

    def checkpoint(self, follower) -> None:
        """由从臂在读取反馈和下发动作之前调用。保持期间只允许中断。"""
        if self.phase == "error":
            raise RuntimeError("采集控制已因故障终止")
        if self.phase == "disabled":
            raise RecordStopped
        if self._controlling:
            self._command()
            if self._disable_requested:
                raise _Disable
            return
        self._controlling = True
        try:
            self._check(follower)
        finally:
            self._controlling = False

    def _check(self, follower) -> None:
        try:
            action = self._command()
            if self.phase is None:
                self._publish("active")
            if action == "hold":
                self._hold(follower)
            elif not self._disable_requested:
                return
        except _Disable:
            pass
        except BaseException as exc:
            self._disconnect(follower, exc)
            raise
        self._disconnect(follower, None)
        raise RecordStopped

    def _hold(self, follower) -> None:
        control = HoldControl(self.config, follower)
        period = 1.0 / follow_rate(self.config)
        control.capture()
        self._publish("holding")
        while True:
            time.sleep(period)
            action = self._command()
            if self.phase == "holding" and action == "return":
                self._publish("returning")
            elif self.phase == "returning" and action == "cancel":
                control.cancel_return()
                self._publish("holding")
                continue
            returning = self.phase == "returning"
            _, reached = control.step(returning)
            if returning and reached:
                return

    def _disconnect(self, follower, cause: BaseException | None) -> None:
        self._closing = True
        try:
            disable(follower)
        except BaseException as exc:
            detail = f"从臂失能失败：{exc}"
            if cause is not None:
                detail = f"{cause}；{detail}"
            self._publish("error", detail)
            raise
        finally:
            self._closing = False
        if cause is not None:
            self._publish("error", str(cause) or type(cause).__name__)
        else:
            self._publish("disabled")

    def finish(self, follower) -> None:
        """从臂断开后的回调。主动断开由外层统一确认，不覆盖已记录的故障。"""
        if self._closing or self.phase in ("disabled", "error"):
            return
        try:
            verify_disconnect(follower)
        except Exception as exc:
            self._publish("error", str(exc))
            raise
        cause = sys.exc_info()[1]
        if cause is not None and not isinstance(cause, RecordStopped):
            self._publish("error", str(cause) or type(cause).__name__)
        elif self.phase is not None:
            self._publish("disabled")
