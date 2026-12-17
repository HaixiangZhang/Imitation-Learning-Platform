import pytest

from conftest import camera_device, camera_key, camera_name
from ilbench.config import load
from ilbench.data.record import build_record_args, check_dataset_root
from ilbench.hardware.dm_arm.params import (
    camera_devices,
    gripper_command_path,
    preflight_ports,
    safety_limits,
)
from ilbench.hardware.dm_arm.units import gripper_to_unit, unit_to_gripper


def test_dm_defaults_are_wired():
    config = load([])
    assert config.robot.type == "ilbench_dm_follower"
    assert config.teleoperator.type == "ilbench_dm_leader"
    assert config.robot.plugin == "ilbench.hardware.dm_arm"
    assert config.camera["keys"] == [camera_key()]


def test_record_args_use_camera_group_and_plugin():
    args = build_record_args(load([]))
    assert "--robot.discover_packages_path=ilbench.hardware.dm_arm" in args
    assert "--dataset.push_to_hub=false" in args
    camera_arg = next(arg for arg in args if arg.startswith("--robot.cameras="))
    assert f'"{camera_name()}"' in camera_arg
    assert f'"index_or_path": "{camera_device()}"' in camera_arg
    teleop_arg = next(arg for arg in args if arg.startswith("--teleop.direction="))
    assert teleop_arg == "--teleop.direction=[1, 1, 1, 1, 1, 1]"


def test_record_args_include_timing_safety_and_gripper_file():
    args = build_record_args(load([]))
    assert "--dataset.episode_time_s=60" in args
    assert "--dataset.reset_time_s=10" in args
    assert "--teleop.keyboard_gripper=false" in args
    gripper_arg = next(arg for arg in args if arg.startswith("--teleop.gripper_command_file="))
    assert gripper_arg.endswith("var/record_gripper.txt")
    for key in ("lower", "upper", "max_delta"):
        assert any(arg.startswith(f"--robot.{key}=") for arg in args)


def test_record_resume_requires_existing_dataset(tmp_path):
    root = tmp_path / "dataset"
    with pytest.raises(ValueError, match="record.resume=true"):
        check_dataset_root(root, True)

    (root / "meta").mkdir(parents=True)
    (root / "meta" / "info.json").write_text("{}")
    with pytest.raises(ValueError, match="数据集已存在"):
        check_dataset_root(root, False)
    check_dataset_root(root, True)


def test_safety_limits_must_match_action_dimension():
    config = load([])
    limits = safety_limits(config)
    assert len(limits["lower"]) == 7
    assert gripper_command_path(config).name == "record_gripper.txt"

    with pytest.raises(ValueError, match="7 values"):
        safety_limits(load(["safety.lower=[0.0]"]))


def test_follower_rejects_unsafe_action():
    pytest.importorskip("lerobot")
    import numpy as np

    from ilbench.hardware.dm_arm.config import DMFollowerConfig
    from ilbench.hardware.dm_arm.robot import DMFollower, JOINT_NAMES

    robot = DMFollower(
        DMFollowerConfig(
            port="fake",
            lower=[-1.0] * 7,
            upper=[1.0] * 7,
            max_delta=[0.2] * 7,
        )
    )

    class FakeBus:
        is_open = True

    robot.bus = FakeBus()
    robot._current = np.zeros(7)
    with pytest.raises(ValueError, match="unsafe action"):
        robot.send_action({f"{name}.pos": 5.0 for name in JOINT_NAMES})


def test_leader_file_gripper_command(tmp_path):
    pytest.importorskip("lerobot")
    from ilbench.hardware.dm_arm.config import DMLeaderConfig
    from ilbench.hardware.dm_arm.teleoperator import DMLeader

    path = tmp_path / "gripper.txt"
    leader = DMLeader(
        DMLeaderConfig(port="fake", has_gripper=False, gripper_command_file=str(path))
    )
    path.write_text("close\n")
    leader._poll_gripper_command()
    assert leader._gripper_cmd == 1.0

    path.write_text("toggle\n")
    leader._gripper_file_state = (0, 0)
    leader._poll_gripper_command()
    assert leader._gripper_cmd == 0.0


def test_camera_names_must_match_keys():
    with pytest.raises(ValueError, match="camera.devices"):
        load(['camera.keys=["observation.images.other"]'])


def test_camera_fps_must_match_record_fps():
    with pytest.raises(ValueError, match="record.fps"):
        load([f"camera.devices.{camera_name()}.fps=15"])


def test_ports_must_be_distinct():
    with pytest.raises(ValueError, match="different serial port"):
        load(["robot.args.port=ttyA", "teleoperator.args.port=ttyA"])


def test_gripper_unit_conversion_round_trip():
    for value in (0.0, 0.25, 0.8, 1.0):
        raw = unit_to_gripper(value, 0.0, -5.23)
        assert gripper_to_unit(raw, 0.0, -5.23) == pytest.approx(value)


def test_dm_classes_register_with_lerobot():
    pytest.importorskip("lerobot")
    import ilbench.hardware.dm_arm.config  # noqa: F401
    from lerobot.robots import RobotConfig
    from lerobot.teleoperators import TeleoperatorConfig

    assert "ilbench_dm_follower" in RobotConfig.get_known_choices()
    assert "ilbench_dm_leader" in TeleoperatorConfig.get_known_choices()


def test_can_read_request_matches_dm_usb_adapter(monkeypatch):
    from ilbench.hardware.dm_arm.can import Motor, MotorBus, MotorParam, MotorType

    writes = []

    class Serial:
        is_open = True

        def write(self, data):
            writes.append(data)

        def read_all(self):
            return bytes.fromhex("aa 11 00 11 00 00 00 01 00 33 0a 02 00 00 00 55")

    bus = MotorBus("fake")
    bus._serial = Serial()
    motor = Motor(MotorType.DM4340, 1, 0x11)
    bus.add_motor(motor)
    monkeypatch.setattr("ilbench.hardware.dm_arm.can.time.sleep", lambda _: None)
    assert bus.read_motor_param(motor, MotorParam.CTRL_MODE) == 2
    assert writes == [bytes.fromhex(
        "55 aa 1e 03 01 00 00 00 0a 00 00 00 00 ff 07 00 00 00 08 00 00 "
        "01 00 33 0a 00 00 00 00 00"
    )]


def test_missing_feedback_must_not_be_reported_as_zero():
    from ilbench.hardware.dm_arm.can import Motor, MotorBus, MotorType

    bus = MotorBus("fake", timeout=0)
    motor = Motor(MotorType.DM4340, 1, 0x11)
    bus.refresh_motor_status = lambda m: None
    with pytest.raises(RuntimeError, match="joint_1"):
        bus.refresh_positions({"joint_1": motor})


@pytest.fixture
def fake_dm_bus(monkeypatch):
    pytest.importorskip("lerobot")
    from ilbench.hardware.dm_arm import robot
    from ilbench.hardware.dm_arm.config import DMFollowerConfig

    class Bus:
        is_open = False

        def __init__(self):
            self.disabled = []
            self.enabled = []

        def connect(self):
            self.is_open = True

        def close(self):
            self.is_open = False

        def add_motor(self, motor):
            pass

        def refresh_positions(self, motors):
            for motor in motors.values():
                motor.update_state(0.0, 0.0, 0.0)

        def refresh_motor_status(self, motor):
            pass

        def read_motor_param(self, motor, param):
            return 2

        def switch_control_mode(self, motor, mode):
            return motor.slave_id != 3

        def enable(self, motor):
            self.enabled.append(motor.slave_id)

        def disable(self, motor):
            self.disabled.append(motor.slave_id)

    bus = Bus()
    monkeypatch.setattr(robot, "MotorBus", lambda *args: bus)
    monkeypatch.setattr(robot.time, "sleep", lambda _: None)
    return robot.DMFollower(DMFollowerConfig(port="fake")), bus


def test_read_only_follower_never_controls_motors(fake_dm_bus):
    follower, bus = fake_dm_bus
    follower.connect(read_only=True)
    assert follower.get_observation()["joint_1.pos"] == 0
    with pytest.raises(RuntimeError, match="只读"):
        follower.send_action({})
    follower.disconnect()
    assert not bus.enabled and not bus.disabled and not bus.is_open


def test_partial_enable_failure_disables_before_close(fake_dm_bus):
    follower, bus = fake_dm_bus
    with pytest.raises(RuntimeError, match="joint_3"):
        follower.connect()
    assert bus.enabled == [1, 2]
    assert set(bus.enabled) <= set(bus.disabled)
    assert not bus.is_open


@pytest.mark.parametrize("failure", ["missing", "timeout", "invalid", None])
def test_leader_validates_positions_before_any_register_write(monkeypatch, failure):
    pytest.importorskip("lerobot")
    from ilbench.hardware.dm_arm import teleoperator
    from ilbench.hardware.dm_arm.config import DMLeaderConfig

    calls = []

    class Bus:
        is_connected = False

        def __init__(self, port, motors):
            self.motors = motors

        def connect(self, handshake):
            assert handshake is False
            self.is_connected = True

        def set_baudrate(self, baudrate):
            calls.append(("baudrate", baudrate))

        def sync_read(self, data_name, normalize):
            assert data_name == "Present_Position" and not normalize
            calls.append("read")
            if failure == "timeout":
                raise TimeoutError("no response")
            positions = {name: 2048 for name in self.motors}
            if failure == "missing":
                positions.pop("joint_6")
            if failure == "invalid":
                positions["joint_6"] = float("nan")
            return positions

        def disable_torque(self):
            calls.append("disable")

        def configure_motors(self):
            calls.append("configure")

        def disconnect(self, disable_torque):
            calls.append(("close", disable_torque))
            self.is_connected = False

    monkeypatch.setattr(teleoperator, "DynamixelMotorsBus", Bus)
    config = DMLeaderConfig(port="fake-leader", has_gripper=False)
    leader = teleoperator.DMLeader(config)
    expected = [("baudrate", config.baudrate), "read"]
    if failure:
        with pytest.raises(RuntimeError, match=f"fake-leader @ {config.baudrate}") as error:
            leader.connect()
        if failure != "timeout":
            assert "joint_6 (ID 6)" in str(error.value)
        assert calls == [*expected, ("close", False)]
    else:
        leader.connect()
        leader.disconnect()
        assert calls == [*expected, "disable", "configure", ("close", True)]
    assert not leader.is_connected


@pytest.mark.parametrize('code', [0, 1, 8])
def test_enable_requires_fresh_motor_status(monkeypatch, code):
    from ilbench.hardware.dm_arm.can import Motor, MotorBus, MotorType
    bus = MotorBus('fake', timeout=0)
    motor = Motor(MotorType.DM4340, 1, 0x11)
    bus.add_motor(motor)
    monkeypatch.setattr('ilbench.hardware.dm_arm.can.time.sleep', lambda _: None)
    monkeypatch.setattr(bus, '_control_cmd', lambda m, cmd: None)
    monkeypatch.setattr(bus, 'refresh_motor_status', lambda m: bus._process_packet(
        bytes([(code << 4) | 1]) + bytes(7), 0, 0x11))
    if code == 1:
        bus.enable(motor)
    else:
        with pytest.raises(RuntimeError, match='未确认使能'):
            bus.enable(motor)
    assert motor.enabled == (code == 1)


@pytest.mark.parametrize('values, expected', [([2], True), ([1, 2], True), ([1, 1], False)])
def test_mode_switch_uses_readback_without_ack(monkeypatch, values, expected):
    from ilbench.hardware.dm_arm.can import ControlMode, Motor, MotorBus, MotorType
    bus = MotorBus('fake')
    motor = Motor(MotorType.DM4340, 1, 0x11)
    replies = iter(values)
    writes = []
    monkeypatch.setattr('ilbench.hardware.dm_arm.can.time.sleep', lambda _: None)
    monkeypatch.setattr(bus, 'read_motor_param', lambda *args: next(replies))
    monkeypatch.setattr(bus, '_write_param', lambda *args: writes.append(args))
    assert bus.switch_control_mode(motor, ControlMode.POS_VEL) is expected
    assert len(writes) == len(values) - 1
