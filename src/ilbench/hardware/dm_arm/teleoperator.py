import logging
import time
from pathlib import Path
from typing import Any

import numpy as np

from lerobot.motors import Motor, MotorNormMode
from lerobot.motors.dynamixel import DynamixelMotorsBus, OperatingMode
from lerobot.teleoperators import Teleoperator
from lerobot.utils.errors import DeviceAlreadyConnectedError, DeviceNotConnectedError

from .config import DMLeaderConfig
from .feedback import LeaderReader
from .record_follow import RecordFollow, active_follow
from .record_keyboard import MAX_AGE_S, read_command
from .units import leader_angles

logger = logging.getLogger(__name__)

LEADER_MOTORS = {
    "joint_1": Motor(1, "xl330-m288", MotorNormMode.DEGREES),
    "joint_2": Motor(2, "xl330-m288", MotorNormMode.DEGREES),
    "joint_3": Motor(3, "xl330-m288", MotorNormMode.DEGREES),
    "joint_4": Motor(4, "xl330-m288", MotorNormMode.DEGREES),
    "joint_5": Motor(5, "xl330-m077", MotorNormMode.DEGREES),
    "joint_6": Motor(6, "xl330-m077", MotorNormMode.DEGREES),
    "gripper": Motor(7, "xl330-m077", MotorNormMode.DEGREES),
}


def leader_motors(has_gripper: bool) -> dict[str, Motor]:
    motors = dict(LEADER_MOTORS)
    if not has_gripper:
        motors.pop("gripper", None)
    return motors


class DMLeader(Teleoperator):
    """Dynamixel 主臂：6 个关节，可选第 7 轴夹爪。"""

    config_class = DMLeaderConfig
    name = "ilbench_dm_leader"

    def __init__(self, config: DMLeaderConfig):
        super().__init__(config)
        self.config = config
        self.bus = DynamixelMotorsBus(
            port=config.port,
            motors=leader_motors(config.has_gripper),
        )
        self._verified = False
        self._gripper_cmd = 0.0
        self._follow = None
        self._key_listener = None
        self._gripper_file_state: tuple[int, int, int] | None = None

    @property
    def action_features(self) -> dict[str, type]:
        features = {f"{name}.pos": float for name in self.bus.motors}
        features.setdefault("gripper.pos", float)
        return features

    @property
    def feedback_features(self) -> dict[str, type]:
        return {}

    @property
    def is_connected(self) -> bool:
        return self.bus.is_connected

    @property
    def is_calibrated(self) -> bool:
        return True

    def calibrate(self) -> None:
        pass

    def connect(self, calibrate: bool = False, *, reader: LeaderReader | None = None) -> None:
        if self.is_connected:
            raise DeviceAlreadyConnectedError(f"{self} already connected")
        if self.config.record_caps is not None:
            if active_follow.get() is not None:
                raise DeviceAlreadyConnectedError("已有主臂采集会话")
            self._follow = RecordFollow(self.config)
            reader = self._follow.reader
        self._verified = False
        try:
            self.bus.connect(handshake=False)
            self.bus.set_baudrate(self.config.baudrate)
            # 错接串口或任一电机离线时，连失能寄存器也不能写入。
            if reader is None:
                self._read_positions()
            else:
                reader.read(self._read_positions)
            self._verified = True
            self.configure()
            if self._follow is not None:
                if not self.config.has_gripper and self.config.gripper_command_file:
                    message = read_command(Path(self.config.gripper_command_file), None)
                    self._gripper_file_state = message[0] if message else None
                active_follow.set(self._follow)
            if self.config.keyboard_gripper:
                self._start_keyboard_gripper()
        except BaseException as exc:
            try:
                self.disconnect()
            except Exception:
                logger.exception("failed to close leader after setup error")
            if isinstance(exc, Exception):
                ids = [motor.id for motor in self.bus.motors.values()]
                raise RuntimeError(
                    f"主臂连接失败（{self.config.port} @ {self.config.baudrate}，ID {ids}），"
                    f"请检查主从臂串口、波特率、供电和电机 ID：{exc}"
                ) from exc
            raise

    def configure(self) -> None:
        self.bus.disable_torque()
        self.bus.configure_motors()
        if "gripper" not in self.bus.motors:
            return
        self.bus.write("Torque_Enable", "gripper", 0, normalize=False)
        self.bus.write(
            "Operating_Mode",
            "gripper",
            OperatingMode.CURRENT_POSITION.value,
            normalize=False,
        )
        self.bus.write("Current_Limit", "gripper", 100, normalize=False)
        self.bus.write("Torque_Enable", "gripper", 1, normalize=False)
        self.bus.write(
            "Goal_Position",
            "gripper",
            self.config.gripper_open_pos,
            normalize=False,
        )

    def setup_motors(self) -> None:
        for name in self.bus.motors:
            input(f"Connect the controller board to the '{name}' motor only and press enter.")
            self.bus.setup_motor(name)
            print(f"'{name}' motor id set to {self.bus.motors[name].id}")

    def _read_positions(self) -> dict[str, int]:
        raw = self.bus.sync_read(normalize=False, data_name="Present_Position")
        missing = [
            f"{name} (ID {motor.id})" for name, motor in self.bus.motors.items()
            if raw.get(name) is None or not np.isfinite(raw[name])
        ]
        if missing:
            raise RuntimeError("主臂缺少有效位置反馈：" + ", ".join(missing))
        return raw

    def get_action(self) -> dict[str, float]:
        if not self.is_connected:
            raise DeviceNotConnectedError(f"{self} is not connected")
        if self._follow is not None:
            return self._follow.action(self)
        return self._mapped_action()

    def _mapped_action(self) -> dict[str, float]:
        start = time.perf_counter()
        raw = self._read_positions()
        action = {f"joint_{i}.pos": q for i, q in enumerate(leader_angles(raw, self.config), 1)}
        if "gripper" in self.bus.motors:
            span = self.config.gripper_open_pos - self.config.gripper_closed_pos
            action["gripper.pos"] = 1 - (
                raw["gripper"] - self.config.gripper_closed_pos
            ) / span
        else:
            self._poll_gripper_command()
            action["gripper.pos"] = float(self._gripper_cmd)
        logger.debug("%s read action in %.1fms", self, (time.perf_counter() - start) * 1e3)
        return action

    def send_feedback(self, feedback: dict[str, Any]) -> None:
        raise NotImplementedError("DM leader does not support force feedback yet")

    def disconnect(self) -> None:
        if self._follow is not None:
            self._follow.close()
            self._follow = None
        if self._key_listener is not None:
            try:
                self._key_listener.stop()
            finally:
                self._key_listener = None
        if self.bus.is_connected:
            try:
                self.bus.disconnect(disable_torque=self._verified)
            except Exception:
                # LeRobot 在失能失败时可能尚未关闭串口。
                if self.bus.is_connected:
                    self.bus.disconnect(disable_torque=False)
                raise

    def _start_keyboard_gripper(self) -> None:
        try:
            from lerobot.utils.keyboard_input import create_key_listener

            self._key_listener = create_key_listener(
                self._on_gripper_key,
                controls_help="o=张开, c=闭合, 空格=切换",
            )
        except Exception as exc:
            logger.warning("Gripper keyboard control unavailable: %s", exc)
            self._key_listener = None
            return
        if self._key_listener is None:
            logger.warning(
                "Gripper keyboard control unavailable: no usable display and stdin is not a TTY."
            )
        else:
            print("Gripper keyboard control: 'o' = open, 'c' = close, space = toggle")

    def _on_gripper_key(self, name: str) -> None:
        if name == "o":
            self._gripper_cmd = 0.0
            print("[gripper] open")
        elif name == "c":
            self._gripper_cmd = 1.0
            print("[gripper] close")
        elif name == "space":
            self._gripper_cmd = 1.0 - self._gripper_cmd
            print(f"[gripper] {'close' if self._gripper_cmd > 0.5 else 'open'}")

    def _poll_gripper_command(self) -> None:
        """读取夹爪命令文件；供 Web 采集或无 TTY 的进程控制夹爪。"""
        value = self.config.gripper_command_file
        if not value:
            return
        path = Path(value)
        try:
            message = read_command(path, self._gripper_file_state)
            if message is None:
                return
            self._gripper_file_state, command, stamp = message
            command = command.lower()
        except OSError as exc:
            logger.warning("Failed to read gripper command file %s: %s", path, exc)
            return
        step = self.config.gripper_step
        if step is not None and command in ("open", "close", "toggle"):
            if not 0 <= time.time() - stamp <= MAX_AGE_S:
                return
            opening = command == "open" or (command == "toggle" and self._gripper_cmd >= 0.5)
            self._gripper_cmd = min(1.0, max(0.0, self._gripper_cmd + (-step if opening else step)))
        elif command == "open":
            self._gripper_cmd = 0.0
        elif command == "close":
            self._gripper_cmd = 1.0
        elif command == "toggle":
            self._gripper_cmd = 1.0 - self._gripper_cmd
        else:
            logger.warning("Unknown gripper command %r in %s", command, path)
