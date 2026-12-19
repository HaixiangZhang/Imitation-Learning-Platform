from functools import cached_property
from types import SimpleNamespace
import logging
import time
from typing import Any

import numpy as np

from lerobot.cameras.utils import make_cameras_from_configs
from lerobot.robots import Robot
from lerobot.utils.errors import DeviceAlreadyConnectedError, DeviceNotConnectedError

from .can import ControlMode, Motor, MotorBus, MotorParam, MotorType
from .config import DMFollowerConfig
from .record_follow import active_follow
from .record_keyboard import active_keyboard
from .units import gripper_to_unit, unit_to_gripper
from ...runtime.safety import Safety
from ...runtime.record_session import current_session, recording_io

logger = logging.getLogger(__name__)

MOTOR_LAYOUT = {
    "joint_1": (MotorType.DM4340, 0x01, 0x11),
    "joint_2": (MotorType.DM4340, 0x02, 0x12),
    "joint_3": (MotorType.DM4340, 0x03, 0x13),
    "joint_4": (MotorType.DM4310, 0x04, 0x14),
    "joint_5": (MotorType.DM4310, 0x05, 0x15),
    "joint_6": (MotorType.DM4310, 0x06, 0x16),
    "gripper": (MotorType.DM4310, 0x07, 0x17),
}

JOINT_NAMES = list(MOTOR_LAYOUT)


def follower_motors() -> dict[str, Motor]:
    return {
        name: Motor(motor_type, slave_id, master_id)
        for name, (motor_type, slave_id, master_id) in MOTOR_LAYOUT.items()
    }


class DMFollower(Robot):
    """DM 从臂：6 个关节 + 1 个夹爪，通过 USB-CAN 控制。"""

    config_class = DMFollowerConfig
    name = "ilbench_dm_follower"

    # 机械限位，避免模型输出把关节推到结构件上
    JOINT_LIMITS = {
        "joint_4": (-100 / 180 * np.pi, 100 / 180 * np.pi),
        "joint_5": (-90 / 180 * np.pi, 90 / 180 * np.pi),
    }
    DM4310_TORQUE_CONSTANT = 0.945
    EMIT_VELOCITY_SCALE = 100
    EMIT_CURRENT_SCALE = 1000
    DM4310_SPEED = 200 / 60 * 2 * np.pi
    DM4340_SPEED = 52.5 / 60 * 2 * np.pi

    def __init__(self, config: DMFollowerConfig, *, follow_limits: list[float] | None = None):
        super().__init__(config)
        self.config = config
        self.recording = current_session.get()
        self.disable_failed = False
        self.motors = follower_motors()
        self.bus: MotorBus | None = None
        self._read_only = False
        self.safety = Safety(config) if config.lower is not None else None
        self.follow_safety = None
        if follow_limits is not None:
            self.follow_safety = Safety(SimpleNamespace(
                lower=config.lower, upper=config.upper, max_delta=follow_limits,
            ))
        self._current: np.ndarray | None = None
        self.cameras = make_cameras_from_configs(config.cameras or {})

    @property
    def _motors_ft(self) -> dict[str, type]:
        return {f"{name}.pos": float for name in self.motors}

    @property
    def _cameras_ft(self) -> dict[str, tuple]:
        return {
            name: (camera.height, camera.width, 3)
            for name, camera in (self.config.cameras or {}).items()
        }

    @cached_property
    def observation_features(self) -> dict[str, type | tuple]:
        return {**self._motors_ft, **self._cameras_ft}

    @cached_property
    def action_features(self) -> dict[str, type]:
        return self._motors_ft

    @property
    def is_connected(self) -> bool:
        return self.bus is not None and self.bus.is_open and all(
            camera.is_connected for camera in self.cameras.values()
        )

    @property
    def is_calibrated(self) -> bool:
        return True

    def calibrate(self) -> None:
        pass

    def configure(self) -> None:
        pass

    @recording_io
    def connect(self, *, read_only: bool = False) -> None:
        if self.is_connected:
            raise DeviceAlreadyConnectedError(f"{self} already connected")
        self.disable_failed = False
        self._read_only = read_only
        self.bus = MotorBus(self.config.port, self.config.baudrate)
        try:
            self.bus.connect()
            for motor in self.motors.values():
                self.bus.add_motor(motor)
            for name, motor in self.motors.items():
                vmax = self.bus.read_motor_param(motor, MotorParam.VMAX)
                if vmax is None or not np.isfinite(vmax) or vmax <= 0:
                    raise RuntimeError(f"{name} 速度反馈量程 VMAX 无效，取消连接，请检查从臂通信")
                motor.feedback_vmax = float(vmax)
            for camera in self.cameras.values():
                camera.connect()
            if not read_only:
                self._configure()
        except BaseException:
            self.disconnect()
            raise

    def _configure(self) -> None:
        # 全部关节响应后才允许切模式、使能、回零。
        failed = []
        for name, motor in self.motors.items():
            for _ in range(3):
                self.bus.refresh_motor_status(motor)
                time.sleep(0.01)
            if self.bus.read_motor_param(motor, MotorParam.CTRL_MODE) is None:
                failed.append(name)
        if failed:
            raise RuntimeError(
                "DM follower motor(s) did not respond: "
                + ", ".join(failed)
                + ". Check 24V power, CAN wiring, serial port and motor IDs."
            )
        self.bus.refresh_positions(self.motors)
        for name, motor in self.motors.items():
            if not self.bus.switch_control_mode(motor, ControlMode.POS_VEL):
                raise RuntimeError(f"{name} 无法切换位置速度模式，请检查 CAN 通信")

        # 保持原有整定值，所有模式和参数确认成功后才开始使能。
        for name in ("joint_1", "joint_2", "joint_3"):
            for param, value in ((MotorParam.ACC, 10.0), (MotorParam.DEC, -10.0),
                                 (MotorParam.KP_APR, 200), (MotorParam.KI_APR, 10)):
                if not self.bus.change_motor_param(self.motors[name], param, value):
                    raise RuntimeError(f"{name} {param.name} 未确认生效（目标 {value}），请检查驱动参数与通信")
        if not self.bus.change_motor_param(self.motors["gripper"], MotorParam.KP_APR, 100):
            raise RuntimeError("夹爪 KP_APR 未确认生效，请检查驱动参数与通信")
        for motor in self.motors.values():
            if self.recording:
                self.recording.check_start()
            self.bus.enable(motor)
        if self.recording:
            self.recording.check_start()
        self._home_gripper()
        self.bus.refresh_positions(self.motors)
        inactive = [f"{name}={m.status_code}" for name, m in self.motors.items() if not m.enabled]
        if inactive:
            raise RuntimeError("从臂初始化后未保持使能，请检查电机状态码：" + ", ".join(inactive))

    def _home_gripper(self) -> None:
        gripper = self.motors["gripper"]
        if not self.bus.switch_control_mode(gripper, ControlMode.VEL):
            raise RuntimeError("夹爪无法切换速度模式，已取消回零")
        self.bus.control_vel(gripper, 10.0)
        deadline = time.monotonic() + 5.0
        while True:
            if self.recording:
                self.recording.check_start()
            self.bus.refresh_motor_status(gripper)
            if gripper.torque > 1.2:
                self.bus.control_vel(gripper, 0.0)
                self.bus.disable(gripper)
                self.bus.set_zero_position(gripper)
                time.sleep(0.2)
                if self.recording:
                    self.recording.check_start()
                self.bus.enable(gripper)
                break
            if time.monotonic() > deadline:
                self.bus.control_vel(gripper, 0.0)
                raise RuntimeError("gripper homing timed out; check gripper motor and power")
            time.sleep(0.01)
        if not self.bus.switch_control_mode(gripper, ControlMode.TORQUE_POS):
            raise RuntimeError("夹爪无法切换力位模式，请检查 CAN 通信")

    @recording_io
    def get_observation(self) -> dict[str, Any]:
        follow = active_follow.get()
        if follow is not None:
            follow.pending = None
            follow.frame = None
            follow.deadline = 0.0
        keyboard = active_keyboard.get()
        if keyboard is not None:
            keyboard.frame = None
        if not self.is_connected:
            raise DeviceNotConnectedError(f"{self} is not connected")
        observation: dict[str, Any] = {}
        positions: list[float] = []
        self.bus.refresh_positions(self.motors)
        for name, motor in self.motors.items():
            position = motor.position
            if name == "gripper":
                position = gripper_to_unit(
                    position,
                    self.config.gripper_open_pos,
                    self.config.gripper_closed_pos,
                )
            observation[f"{name}.pos"] = position
            positions.append(position)
        self._current = np.asarray(positions, dtype=float)
        if keyboard is not None or follow is not None:
            sampled = time.monotonic()
        # 保持和回零只依赖关节反馈，不让相机延迟阻塞安全控制。
        if not self.recording or not self.recording.control.busy:
            for name, camera in self.cameras.items():
                observation[name] = camera.async_read()
                if self.recording and not hasattr(camera, 'read_latest'):
                    self.recording.frames[name] = observation[name]
        if keyboard is not None:
            keyboard.frame = (sampled, self._current.copy(), self.safety)
        if follow is not None:
            follow.frame = (sampled, self, positions)
        return observation

    def _current_state(self) -> np.ndarray:
        """安全门控用的上一时刻状态；get_observation 未调用时按需读取。"""
        if self._current is None:
            values: list[float] = []
            self.bus.refresh_positions(self.motors)
            for name, motor in self.motors.items():
                position = motor.position
                if name == "gripper":
                    position = gripper_to_unit(
                        position,
                        self.config.gripper_open_pos,
                        self.config.gripper_closed_pos,
                    )
                values.append(position)
            self._current = np.asarray(values, dtype=float)
        return self._current

    @recording_io
    def send_action(self, action: dict[str, Any], *, velocity_limit: float | None = None,
                    follow_previous: list[float] | None = None) -> dict[str, Any]:
        if not self.is_connected:
            raise DeviceNotConnectedError(f"{self} is not connected")
        if self._read_only:
            raise RuntimeError("只读连接禁止下发动作")
        follow = active_follow.get()
        guard = self.follow_safety
        sent_sample = None
        if follow is not None and not (self.recording and self.recording.control.busy):
            if time.monotonic() >= follow.deadline:
                raise TimeoutError("主从反馈超时，已丢弃过期目标并停止跟随")
            follow.deadline = 0.0
            follow_previous, guard, sent_sample = follow.consume(self, action)
        velocity = self.config.joint_velocity_scaling * self.DM4340_SPEED
        if velocity_limit is not None:
            if not np.isfinite(velocity_limit) or velocity_limit <= 0:
                raise ValueError("从臂速度上限必须为有限正数")
            velocity = min(velocity, velocity_limit)
        goals = {
            key.removesuffix(".pos"): value
            for key, value in action.items()
            if key.endswith(".pos")
        }
        missing = set(self.motors) - set(goals)
        if missing:
            raise ValueError(f"missing joint targets: {sorted(missing)}")

        if self.safety is not None:
            target = np.asarray([goals[name] for name in JOINT_NAMES], dtype=float)
            current = self._current_state()
            if follow_previous is None:
                self.safety.check(target, current)
            else:
                if guard is None or velocity_limit is not None:
                    raise ValueError("当前控制模式不允许扩大跟随目标距离")
                # 两道独立校验：上一指令到本帧的步长、实测位置到目标的距离。
                # 夹爪始终相对实测开度限幅，不参与六轴追赶。
                self.safety.check(target, [*follow_previous[:6], current[6]])
                guard.check(target, current)
            goals = dict(zip(JOINT_NAMES, target.tolist()))
        self._current = np.asarray([goals[name] for name in JOINT_NAMES], dtype=float)

        for name, motor in self.motors.items():
            target = goals[name]
            if name == "gripper":
                target = float(np.clip(target, 0.0, 1.0))
                self.bus.control_pos_force(
                    motor,
                    unit_to_gripper(target, self.config.gripper_open_pos, self.config.gripper_closed_pos),
                    self.DM4310_SPEED * self.EMIT_VELOCITY_SCALE,
                    self.config.max_gripper_torque / self.DM4310_TORQUE_CONSTANT * self.EMIT_CURRENT_SCALE,
                )
            else:
                if name in self.JOINT_LIMITS:
                    low, high = self.JOINT_LIMITS[name]
                    target = float(np.clip(target, low, high))
                self.bus.control_pos_vel(
                    motor,
                    target,
                    velocity,
                )
        if sent_sample is not None:
            follow.last_command, follow.last_sample = sent_sample
        return {f"{name}.pos": value for name, value in goals.items()}

    @recording_io
    def disconnect(self) -> None:
        self._current = None
        if self.bus is not None:
            if self.bus.is_open and not self._read_only:
                for motor in self.motors.values():
                    try:
                        self.bus.disable(motor)
                    except Exception:
                        self.disable_failed = True
                        logger.exception("failed to disable %s", motor.slave_id)
            self.bus.close()
            self.bus = None
        for camera in self.cameras.values():
            try:
                camera.disconnect()
            except Exception:
                logger.exception("failed to disconnect camera")
