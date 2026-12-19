import math
from dataclasses import dataclass, field

from lerobot.cameras import CameraConfig
from lerobot.robots import RobotConfig
from lerobot.teleoperators import TeleoperatorConfig


@RobotConfig.register_subclass("ilbench_dm_follower")
@dataclass
class DMFollowerConfig(RobotConfig):
    port: str = ""
    baudrate: int = 115200
    joint_velocity_scaling: float = 1.0
    max_gripper_torque: float = 1.0
    gripper_open_pos: float = 0.0
    gripper_closed_pos: float = -5.23
    # 来自 configs/safety 的动作限位；三项同时为空表示不启用。
    lower: list[float] | None = None
    upper: list[float] | None = None
    max_delta: list[float] | None = None
    cameras: dict[str, CameraConfig] | None = None

    def __post_init__(self):
        if not self.port:
            raise ValueError("dm_follower.port is required")
        if not 0.0 < self.joint_velocity_scaling <= 1.0:
            raise ValueError("joint_velocity_scaling must be in (0, 1]")
        if self.max_gripper_torque <= 0.0:
            raise ValueError("max_gripper_torque must be greater than 0")
        if self.gripper_open_pos == self.gripper_closed_pos:
            raise ValueError("gripper_open_pos and gripper_closed_pos must differ")
        if any(value is not None for value in (self.lower, self.upper, self.max_delta)):
            if any(value is None for value in (self.lower, self.upper, self.max_delta)):
                raise ValueError("lower, upper and max_delta must be provided together")
            if len(self.lower) != len(self.upper) or len(self.lower) != len(self.max_delta):
                raise ValueError("lower, upper and max_delta must have the same length")
            for low, high, delta in zip(self.lower, self.upper, self.max_delta):
                if low >= high or delta <= 0:
                    raise ValueError("safety limits require lower < upper and max_delta > 0")
        if self.cameras is None:
            self.cameras = {}
        super().__post_init__()


@TeleoperatorConfig.register_subclass("ilbench_dm_leader")
@dataclass
class DMLeaderConfig(TeleoperatorConfig):
    port: str = ""
    baudrate: int = 115200
    gripper_open_pos: int = 2280
    gripper_closed_pos: int = 1670
    has_gripper: bool = True
    keyboard_gripper: bool = False
    # 文件命令通道：open / close / toggle，供 Web 或无 TTY 的采集进程使用。
    gripper_command_file: str | None = None
    gripper_step: float | None = None
    # 仅 LeRobot 采集入口传入，普通遥操作直接使用 AbsoluteFollow。
    record_caps: list[float] | None = None
    record_fps: float | None = None  # 自动沿用 dataset.fps
    startup_max_error_rad: float | None = None
    startup_tolerance_rad: float | None = None
    leader_read_retries: int | None = None
    leader_timeout_s: float | None = None
    direction: list[int] = field(default_factory=lambda: [1] * 6)
    offset: list[float] = field(default_factory=lambda: [0.0] * 6)

    def __post_init__(self):
        if not self.port:
            raise ValueError("dm_leader.port is required")
        if self.gripper_step is not None and not 0 < self.gripper_step <= 1:
            raise ValueError("gripper_step must be in (0, 1]")
        if len(self.direction) != 6 or any(value not in (-1, 1) for value in self.direction):
            raise ValueError("direction must contain six values, each -1 or 1")
        if len(self.offset) != 6:
            raise ValueError("offset must contain six values")
        if self.gripper_open_pos == self.gripper_closed_pos:
            raise ValueError("gripper_open_pos and gripper_closed_pos must differ")
        self.direction = [int(value) for value in self.direction]
        self.offset = [float(value) for value in self.offset]


@TeleoperatorConfig.register_subclass("ilbench_dm_keyboard")
@dataclass(kw_only=True)
class DMKeyboardConfig(TeleoperatorConfig):
    gripper_command_file: str
    step: float
    max_delta: float

    def __post_init__(self):
        if not self.gripper_command_file.strip():
            raise ValueError("键盘采集需要命令文件")
        if not all(math.isfinite(x) and x > 0 for x in (self.step, self.max_delta)):
            raise ValueError("键盘采集 step、max_delta 必须为有限正数")
