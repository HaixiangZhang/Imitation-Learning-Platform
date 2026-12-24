import math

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
def position_bus(monkeypatch):
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm import can

    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(can, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    bus = can.MotorBus("fake", timeout=0.02)
    motors = {f"joint_{i}": can.Motor(can.MotorType.DM4340, i, 16 + i) for i in (1, 2)}
    for motor in motors.values():
        bus.add_motor(motor)
    return bus, motors, clock


def test_only_missing_axis_is_queried_again(position_bus):
    bus, motors, clock = position_bus
    sent = []

    def send(can_id, *payload):
        assert can_id == 0x7FF and payload[1:] == (0, 0xCC, 0, 0, 0, 0)
        sent.append((payload[0], clock.now))
        if len(sent) == 1:
            motors["joint_1"].update_state(1, 0, 0)
            # 第二轴的旧回包先于它的查询到达，不能用于本轮。
            motors["joint_2"].update_state(-1, 0, 0)
        elif len(sent) == 3:
            motors["joint_2"].update_state(2, 0, 0)

    bus._send = send
    bus.refresh_positions(motors)
    assert [mid for mid, _ in sent] == [1, 2, 2]
    assert sent[1][1] == pytest.approx(bus.QUERY_GAP_S)
    assert sent[2][1] - sent[1][1] == pytest.approx(bus.REQUERY_AFTER_S)
    assert motors["joint_2"].position == 2
    assert bus.position_retries == {2: 1}


@pytest.mark.parametrize("timeout, expected", [(0.004, [1, 2]), (0.02, [1, 2, 1, 2])])
def test_position_retry_does_not_extend_timeout(position_bus, timeout, expected):
    bus, motors, clock = position_bus
    bus.timeout = timeout
    sent = []
    bus.refresh_motor_status = lambda motor: sent.append(motor.slave_id)
    with pytest.raises(RuntimeError, match="joint_1, joint_2"):
        bus.refresh_positions(motors)
    assert sent == expected
    assert clock.now == pytest.approx(bus.QUERY_GAP_S + timeout)


def test_retry_skips_axis_recovered_during_first_requery(position_bus):
    bus, motors, _ = position_bus
    sent = []

    def query(motor):
        sent.append(motor.slave_id)
        if len(sent) == 3:
            for m in motors.values():
                m.update_state(1, 0, 0)

    bus.refresh_motor_status = query
    bus.refresh_positions(motors)
    assert sent == [1, 2, 1]
    assert bus.position_retries == {1: 1}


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


def test_mode_failure_prevents_any_enable(fake_dm_bus):
    follower, bus = fake_dm_bus
    with pytest.raises(RuntimeError, match="joint_3"):
        follower.connect()
    assert not bus.enabled
    assert not bus.is_open


def test_partial_enable_failure_disables_before_close(fake_dm_bus):
    follower, bus = fake_dm_bus
    bus.switch_control_mode = lambda *_: True
    bus.change_motor_param = lambda *_: True

    def enable(motor):
        if motor.slave_id == 3:
            raise RuntimeError("enable failed")
        bus.enabled.append(motor.slave_id)

    bus.enable = enable
    with pytest.raises(RuntimeError, match="enable failed"):
        follower.connect()
    assert bus.enabled == [1, 2]
    assert set(bus.enabled) <= set(bus.disabled)
    assert not bus.is_open


def test_leader_retry_discards_queued_partial_packet():
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.feedback import LeaderReader, read_leader_frame

    events = []

    class Serial:
        in_waiting = 0

        def reset_input_buffer(self):
            events.append("discard")
            self.in_waiting = 0

    serial = Serial()

    def sync_read(data_name, normalize):
        assert data_name == "Present_Position" and not normalize
        assert serial.in_waiting == 0
        events.append("read")
        if len(events) == 1:
            serial.in_waiting = 8
            raise ConnectionError("Incorrect status packet")
        return {"joint_1": 2048}

    bus = SimpleNamespace(port_handler=SimpleNamespace(ser=serial), sync_read=sync_read)
    reader = LeaderReader(load([]))
    assert reader.read(lambda: read_leader_frame(bus)) == {"joint_1": 2048}
    assert events == ["read", "discard", "read"]
    assert (reader.retry_count, reader.recoveries) == (1, 1)


def test_leader_deadline_preserves_sdk_error(monkeypatch):
    from concurrent.futures import Future
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm import feedback

    reader = feedback.LeaderReader(load([]))
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(feedback, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def no_packet():
        clock.now += 0.042
        raise ConnectionError("There is no status packet!")

    def submit(fn, *args):
        future = Future()
        try:
            future.set_result(fn(*args))
        except TimeoutError as exc:
            future.set_exception(exc)
        return future

    with pytest.raises(TimeoutError, match="no status packet") as error:
        reader.bounded_read(SimpleNamespace(submit=submit), no_packet, 0.12)
    assert isinstance(error.value.__cause__, ConnectionError)
    assert (reader.retry_count, reader.recoveries) == (2, 0)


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


@pytest.fixture
def hold_arm():
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.teleop import JOINT_NAMES

    class Arm:
        def __init__(self):
            self.motors = {name: SimpleNamespace(enabled=True, velocity=0.0) for name in JOINT_NAMES}
            self.values = [0.05, 0.1, -0.015831, -0.05, 0.04, -0.05, 0.43]
            self.commands = []

        def get_observation(self):
            return {f"{name}.pos": q for name, q in zip(JOINT_NAMES, self.values)}

        def send_action(self, action, *, velocity_limit):
            self.commands.append((list(action.values()), velocity_limit))

    return Arm()


def test_fixed_hold_and_measured_return(hold_arm):
    from ilbench.hardware.dm_arm.teleop import HoldControl

    c = load([])
    ctrl = HoldControl(c, hold_arm)
    assert not hold_arm.commands
    fixed = ctrl.capture()
    assert fixed[2] == 0 and fixed[-1] == 0.43
    hold_arm.values[0] += 0.01
    hold_arm.values[-1] += 0.01
    assert ctrl.step(False) == (fixed, False)
    assert ctrl.step(False) == (fixed, False)
    target, reached = ctrl.step(True)
    assert not reached
    assert target[-1] == fixed[-1]
    assert target[0] == pytest.approx(hold_arm.values[0] - c.teleop.return_speed_rad_s / c.teleoperator.freq)
    assert target[3] > hold_arm.values[3]
    assert all(speed == c.teleop.return_speed_rad_s for _, speed in hold_arm.commands)
    hold_arm.values[:6] = [0.0] * 6
    hold_arm.motors["joint_3"].velocity = 1.0
    for _ in range(c.teleop.return_settle_frames):
        assert not ctrl.step(True)[1]
    hold_arm.motors["joint_3"].velocity = 0.0
    for i in range(c.teleop.return_settle_frames):
        target, reached = ctrl.step(True)
        assert reached is (i == c.teleop.return_settle_frames - 1)
        assert target == [0.0] * 6 + [fixed[-1]]


@pytest.mark.parametrize("failure", ["disabled", "missing", "nan", "bounds", "gripper"])
def test_hold_invalid_feedback_never_sends(hold_arm, failure):
    from ilbench.hardware.dm_arm.teleop import HoldControl

    if failure == "disabled":
        hold_arm.motors["joint_4"].enabled = False
    if failure == "missing":
        hold_arm.motors.pop("gripper")
    if failure == "nan":
        hold_arm.values[0] = float("nan")
    if failure == "bounds":
        hold_arm.values[2] = -0.2
    if failure == "gripper":
        hold_arm.values[-1] = 1.1
    with pytest.raises((ValueError, RuntimeError)):
        HoldControl(load([]), hold_arm).capture()
    assert not hold_arm.commands


@pytest.mark.parametrize("case", ["timeout", "stall", "stale", "stop"])
def test_return_safety_interruptions(hold_arm, monkeypatch, case):
    from threading import Event
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm import teleop

    now = [0.0]
    monkeypatch.setattr(teleop, "time", SimpleNamespace(monotonic=lambda: now[0]))
    stop = Event()
    c = load([])
    ctrl = teleop.HoldControl(c, hold_arm, stop=stop)
    ctrl.capture()
    ctrl.step(True)
    original = hold_arm.get_observation

    def read():
        if case == "stale":
            now[0] += c.teleop.hold_feedback_timeout_s
        if case == "stop":
            stop.set()
        return original()

    hold_arm.get_observation = read
    if case == "timeout":
        now[0] = c.teleop.return_timeout_s
    if case == "stall":
        now[0] = c.teleop.return_stall_s
    with pytest.raises((RuntimeError, TimeoutError), match="超时|停滞|取消"):
        ctrl.step(True)
    assert len(hold_arm.commands) == 2


def test_follower_honors_hold_velocity_limit(fake_dm_bus):
    from ilbench.hardware.dm_arm.robot import JOINT_NAMES

    follower, bus = fake_dm_bus
    bus.is_open = True
    follower.bus = bus
    sent = []
    bus.control_pos_vel = lambda motor, q, v: sent.append(v)
    bus.control_pos_force = lambda *args: None
    follower.send_action({f"{name}.pos": 0.0 for name in JOINT_NAMES}, velocity_limit=0.2)
    assert sent == [0.2] * 6
    with pytest.raises(ValueError, match="速度上限"):
        follower.send_action({}, velocity_limit=float("nan"))
    follower.disconnect()


@pytest.mark.parametrize("when", ["before", "leader", "follower"])
def test_pending_hold_discards_unissued_target(hold_arm, when):
    from threading import Event
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.teleop import AbsoluteFollow

    hold = Event()
    stop = Event()
    c = load([])
    hold_arm.values = [0.0] * 7
    leader = SimpleNamespace(get_action=hold_arm.get_observation)
    follow = AbsoluteFollow(leader, hold_arm, c, c.teleoperator.freq)
    original = hold_arm.get_observation

    def request():
        hold.set()
        return original()

    if when == "before":
        hold.set()
    elif when == "leader":
        leader.get_action = request
    else:
        hold_arm.get_observation = request
    assert list(follow.run(stop, hold=hold)) == []
    assert not hold_arm.commands and not stop.is_set()


@pytest.mark.parametrize("origin", ["leader", "follower"])
def test_io_error_isolation_during_follow(hold_arm, origin):
    from threading import Event
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.teleop import LeaderLost, AbsoluteFollow

    c = load([])
    hold_arm.values = [0.0] * 7
    leader = SimpleNamespace(get_action=hold_arm.get_observation)
    follow = AbsoluteFollow(leader, hold_arm, c, c.teleoperator.freq)

    def unplugged():
        raise OSError("USB disconnected")

    if origin == "leader":
        leader.get_action = unplugged
    else:
        hold_arm.get_observation = unplugged
    with pytest.raises(LeaderLost if origin == "leader" else OSError, match="USB disconnected"):
        next(follow.run(Event()))
    assert not hold_arm.commands


@pytest.mark.parametrize("key,value", [
    ("return_timeout_s", 0),
    ("return_stall_s", 31),
    ("return_speed_rad_s", float("nan")),
    ("return_settle_frames", True),
    ("return_settle_speed_rad_s", -0.1),
    ("return_tolerance_rad", 1),
    ("hold_feedback_timeout_s", None),
    ("hold_gripper_tolerance", 1),
])
def test_hold_config_invalid_before_hardware(key, value):
    from ilbench.hardware.dm_arm.teleop import validate_hold_config

    config = load([])
    config.teleop[key] = value
    with pytest.raises(ValueError, match=key):
        validate_hold_config(config)


def test_queued_feedback_cannot_satisfy_next_observation():
    from ilbench.hardware.dm_arm.can import Motor, MotorBus, MotorType

    bus = MotorBus('fake', timeout=0)
    motor = Motor(MotorType.DM4340, 1, 0x11)
    bus.add_motor(motor)
    bus.receive = lambda: motor.update_state(0.1, 0, 0)
    bus.refresh_motor_status = lambda _: None
    with pytest.raises(RuntimeError, match='joint_1'):
        bus.refresh_positions({'joint_1': motor})


@pytest.mark.parametrize('values, expected', [([10], True), ([None], False), ([2, 10], True),
                                              ([2, 2], False), ([2, None], False)])
def test_motor_param_verified_by_readback(monkeypatch, values, expected):
    from ilbench.hardware.dm_arm.can import MotorBus, MotorType, Motor, MotorParam

    bus = MotorBus('fake')
    replies = iter(values)
    writes = []
    monkeypatch.setattr('ilbench.hardware.dm_arm.can.time.sleep', lambda _: None)
    bus.read_motor_param = lambda *_: next(replies)
    bus._write_param = lambda *args: writes.append(args)
    assert bus.change_motor_param(Motor(MotorType.DM4340, 1, 0x11), MotorParam.ACC, 10) is expected
    assert len(writes) == len(values) - 1


def test_unconfirmed_acc_prevents_enable(fake_dm_bus):
    follower, bus = fake_dm_bus
    bus.switch_control_mode = lambda *_: True
    bus.change_motor_param = lambda *_: False
    with pytest.raises(RuntimeError, match='joint_1 ACC'):
        follower.connect()
    assert not bus.enabled and not bus.is_open


def test_send_does_not_request_redundant_gripper_feedback(fake_dm_bus):
    from ilbench.hardware.dm_arm.robot import JOINT_NAMES
    follower, bus = fake_dm_bus
    bus.is_open = True
    follower.bus = bus
    sent = []
    bus.refresh_motor_status = lambda _: pytest.fail('extra feedback query')
    bus.control_pos_vel = lambda *args: sent.append(args)
    bus.control_pos_force = lambda *args: sent.append(args)
    follower.send_action({f'{name}.pos': 0.0 for name in JOINT_NAMES})
    assert len(sent) == 7
    follower.disconnect()


def test_delayed_write_ack_is_not_parameter_readback(monkeypatch):
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.can import MotorBus, MotorType, Motor, MotorParam

    bus = MotorBus('fake')
    motor = Motor(MotorType.DM4340, 1, 0x11)
    bus.add_motor(motor)
    ack = bytes.fromhex('aa 11 00 11 00 00 00 01 00 55 0a 02 00 00 00 55')
    bus._serial = SimpleNamespace(is_open=True, write=lambda _: None, read_all=lambda: ack)
    monkeypatch.setattr('ilbench.hardware.dm_arm.can.time.sleep', lambda _: None)
    assert bus.read_motor_param(motor, MotorParam.CTRL_MODE) is None


@pytest.mark.parametrize("invalid", [None, 0.0, -1.0, float("nan"), float("inf")])
def test_invalid_feedback_vmax_blocks_enable(fake_dm_bus, invalid):
    follower, bus = fake_dm_bus
    bus.read_motor_param = lambda *_: invalid
    with pytest.raises(RuntimeError, match="joint_1.*VMAX"):
        follower.connect()
    assert not bus.enabled and not bus.is_open


def test_feedback_vmax_is_per_motor_and_refreshed_on_connect(fake_dm_bus):
    from ilbench.hardware.dm_arm.can import MotorBus, MotorParam, MotorType

    follower, bus = fake_dm_bus
    def read(motor, param):
        assert param == MotorParam.VMAX
        return 10.0 if motor.slave_id == 1 else 8.0

    bus.read_motor_param = read
    follower.connect(read_only=True)
    decoder = MotorBus("fake")
    for name in ("joint_1", "joint_2"):
        motor = follower.motors[name]
        decoder.add_motor(motor)
        decoder._process_packet(bytes([motor.slave_id, 128, 0, 255, 240, 0, 0, 0]), motor.master_id, 0x11)
    assert follower.motors["joint_1"].velocity == 10
    assert follower.motors["joint_2"].velocity == 8
    assert decoder.LIMITS[MotorType.DM4340][1] == 8
    follower.disconnect()
    bus.read_motor_param = lambda *_: 9.0
    follower.connect(read_only=True)
    assert follower.motors["joint_1"].feedback_vmax == 9
    follower.disconnect()
    assert not bus.enabled and not bus.disabled


@pytest.mark.parametrize("state,vmax,problem", [(0, 10, None), (1, 10, "失能"), (0, None, "VMAX")])
def test_motion_parameter_probe_is_read_only(state, vmax, problem):
    pytest.importorskip("lerobot")
    from types import SimpleNamespace
    from ilbench.hardware.dm_arm.check import check_motion_params
    from ilbench.hardware.dm_arm.can import MotorBus, MotorParam, MotorType, Motor

    motor = Motor(MotorType.DM4340, 1, 0x11)
    motor.status_code = state
    reads = []
    def read(m, param):
        reads.append(param)
        return {MotorParam.PMAX: 12.5, MotorParam.VMAX: vmax, MotorParam.TMAX: 28}.get(param, 1)
    bus = SimpleNamespace(refresh_positions=lambda _: None, read_motor_param=read, LIMITS=MotorBus.LIMITS)
    if problem:
        with pytest.raises(RuntimeError, match=problem):
            check_motion_params(bus, {"joint_1": motor})
    else:
        check_motion_params(bus, {"joint_1": motor})
    assert bool(reads) == (state == 0)


@pytest.mark.parametrize("sign", [1, -1])
def test_follow_lead_grows_only_with_confirmed_progress(sign):
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    from ilbench.hardware.dm_arm.teleop import _follow_target

    c = load([])
    limits = safety_limits(c)
    caps = follow_lead_limits(c)
    assert caps == [0.3] * 6 + [0.1]
    def target(q, prev, prior_q, dq, direction, goal=0.9):
        def row(value):
            return [sign * value] + [0.] * 6
        result = _follow_target(limits, caps, row(q), row(goal), row(prev),
                                None if prior_q is None else row(prior_q), row(direction), row(dq))
        return sign * result[0]

    assert target(0, 0, None, 0, 0.4) == pytest.approx(0.1)
    assert target(0.01, 0.1, 0, 0.5, 0.02) == pytest.approx(0.12)
    assert target(0.02, 0.12, 0.01, 0.5, 0.02) == pytest.approx(0.14)
    assert target(0.12, 0.30, 0.10, 1.0, 0.02) == pytest.approx(0.34)
    # 反向、停滞、速度与位置矛盾或缺少连续采样时，不再维持额外距离。
    for last, speed, direction in [(0.10, 1, -0.01), (0.12, 0, 0.01), (0.10, -1, 0.01), (None, 1, 0.01)]:
        assert target(0.12, 0.30, last, speed, direction) == pytest.approx(0.22)
    assert target(0.12, 0.30, 0.10, 1, -0.1, goal=-0.4) == pytest.approx(0.20)


def test_follow_lead_respects_all_joint_limits_and_keeps_gripper_step():
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    from ilbench.hardware.dm_arm.teleop import _follow_target, TrackingConflict

    c = load([])
    limits = safety_limits(c)
    caps = follow_lead_limits(c)
    def advance(current, previous):
        return _follow_target(limits, caps, current, [9.] * 7, previous,
                              [x - 0.02 for x in current], [0.02] * 6, [1.] * 6)
    assert advance([0.12] * 7, [0.30] * 7) == pytest.approx([0.34] * 6 + [0.22])
    assert advance([x - 0.02 for x in limits['upper']], limits['upper']) == limits['upper']
    with pytest.raises(TrackingConflict):
        advance([0.] * 7, [0.5] * 7)


def test_driver_separates_follow_lead_and_regular_step(fake_dm_bus):
    import numpy as np
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    from ilbench.hardware.dm_arm.robot import DMFollower, JOINT_NAMES
    from ilbench.hardware.dm_arm.runtime import follower_config

    c = load([])
    _, bus = fake_dm_bus
    follower = DMFollower(follower_config(c), follow_limits=follow_lead_limits(c))
    bus.is_open = True
    bus.control_pos_vel = lambda *_: None
    bus.control_pos_force = lambda *_: None
    follower.bus = bus
    follower._current = np.zeros(7)
    action = dict.fromkeys(JOINT_NAMES, 0.0)
    action['joint_1'] = 0.18
    def send(**kw):
        return follower.send_action({f'{k}.pos': v for k, v in action.items()}, **kw)
    for kw in ({}, {'velocity_limit': 0.2}, {'follow_previous': [0.] * 7}):
        with pytest.raises(ValueError, match='unsafe action'):
            send(**kw)
    action['joint_1'] = 0.31
    with pytest.raises(ValueError, match='unsafe action'):
        send(follow_previous=[0.22] + [0.] * 6)
    action['joint_1'] = 0.18
    assert send(follow_previous=[0.1] + [0.] * 6)['joint_1.pos'] == 0.18
    follower.disconnect()


@pytest.mark.parametrize('value', [0., -1., True, float('inf'), float('nan')])
def test_invalid_follow_lead_rejected(value):
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    c = load([])
    c.safety['follow_max_lead_rad'] = value
    with pytest.raises(ValueError, match='follow_max_lead_rad'):
        follow_lead_limits(c)


def test_direct_follow_sends_mapped_absolute_goal_unchanged_inside_bounds():
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    from ilbench.hardware.dm_arm.teleop import _follow_target
    from ilbench.hardware.dm_arm.units import leader_angles

    c = load([])
    # 主从起点不同，目标直接使用现场映射后的绝对角。
    origin = {f'joint_{i}': raw for i, raw in enumerate([3100, 3100, 1100, 2048, 2048, 2048], 1)}
    moved = {k: v + 8 for k, v in origin.items()}
    settings = c.teleoperator.args
    ref = leader_angles(origin, settings)
    actual = leader_angles(moved, settings)
    assert ref == pytest.approx([(v - 2048) * math.tau / 4096 * direction + offset
                                 for v, direction, offset in zip(origin.values(), settings.direction, settings.offset)])
    initial = [0.03, 0.04, 0.15, -0.01, 0.01, 0.02, 0.4]
    motion = [x - y for x, y in zip(actual, ref)]
    goal = actual + [0.4]
    target = _follow_target(safety_limits(c), follow_lead_limits(c), initial, goal, initial, None, motion, [0.] * 6)
    assert target == goal
    # 默认单步范围以外，已确认足够同向运动时也直接下发完整目标，不添加平滑或预测偏移。
    goal = [0.28] * 6 + [0.4]
    result = _follow_target(safety_limits(c), follow_lead_limits(c), [0.12] * 6 + [0.4],
                            goal, [0.26] * 6 + [0.4], [0.10] * 6 + [0.4], [0.02] * 6, [1.] * 6)
    assert result == goal


@pytest.mark.parametrize('sign', [1, -1])
def test_absolute_follow_full_lead_and_controlled_reversal(sign):
    from ilbench.hardware.dm_arm.params import follow_lead_limits
    from ilbench.hardware.dm_arm.teleop import _follow_target

    c = load([])
    def row(value):
        return [sign * value] + [0.] * 6

    def command(current, last, previous, goal, direction):
        return _follow_target(safety_limits(c), follow_lead_limits(c), row(current), row(goal),
                              row(previous), row(last), row(direction), row(1.0))[0] * sign
    full = command(0.12, 0.10, 0.40, 0.9, 0.02)
    assert full == pytest.approx(0.42)
    braking = command(0.12, 0.12, full, -0.2, -0.02)
    assert braking == pytest.approx(0.32)
    assert command(0.12, 0.12, braking, -0.2, 0) == pytest.approx(0.22)
