"""采集键盘的 LeRobot 同帧调用约定；所有反馈均由内存中的假从臂提供。"""

import json
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("lerobot")

from lerobot.teleoperators import TeleoperatorConfig
from lerobot.teleoperators.utils import make_teleoperator_from_config

from ilbench.hardware.dm_arm.config import DMFollowerConfig, DMKeyboardConfig, DMLeaderConfig
from ilbench.hardware.dm_arm.robot import DMFollower


@pytest.fixture
def devices(tmp_path):
    path = tmp_path / "gripper.txt"
    path.write_text("close\n")
    config = DMKeyboardConfig(gripper_command_file=str(path), step=0.5, max_delta=3, calibration_dir=tmp_path)
    assert TeleoperatorConfig.get_known_choices()["ilbench_dm_keyboard"] is DMKeyboardConfig
    keyboard = make_teleoperator_from_config(config)
    robot = DMFollower(DMFollowerConfig(
        port="fake", lower=[-1.0] * 6 + [0.0], upper=[1.0] * 7, max_delta=[0.1] * 7,
        calibration_dir=tmp_path,
    ))
    robot.bus = SimpleNamespace(is_open=True, refresh_positions=lambda motors: None)
    robot.motors["joint_1"].position = 0.25
    keyboard.connect()
    try:
        yield robot, keyboard, path
    finally:
        keyboard.disconnect()
        robot.bus = None


def test_keyboard_holds_feedback_clips_step_and_never_replays(devices):
    robot, keyboard, path = devices
    observation = robot.get_observation()
    assert keyboard.get_action() == observation
    with pytest.raises(RuntimeError, match="本帧"):
        keyboard.get_action()

    message = json.dumps(dict(joint=0, direction=1, time=time.time()))
    path.write_text(message)
    robot.get_observation()
    moved = keyboard.get_action()
    assert moved["joint_1.pos"] == pytest.approx(0.35)
    robot.motors["joint_1"].position = 0.35
    path.write_text(message)
    robot.get_observation()
    assert keyboard.get_action() == moved

    path.write_text("close")
    robot.get_observation()
    assert keyboard.get_action()["gripper.pos"] == pytest.approx(0.1)


def test_keyboard_rejects_bad_feedback_and_unsafe_hold(devices):
    robot, keyboard, _ = devices
    robot.get_observation()
    keyboard.get_action()
    robot.motors["joint_1"].position = 0.8
    robot.get_observation()
    with pytest.raises(ValueError, match=r"unsafe action: joint_1 当前=0.8，目标=0.25.*max_delta=0.1"):
        keyboard.get_action()
    robot.motors["joint_1"].position = float("nan")
    robot.get_observation()
    with pytest.raises(RuntimeError, match="七轴反馈.*joint_1 当前=nan，目标=0.25"):
        keyboard.get_action()


@pytest.mark.parametrize("joint,direction,age", [(7, 1, 0), (1, 2, 0), (True, -1, 0), (0, 1, 1), (0, 1, -1)])
def test_keyboard_discards_invalid_and_stale_commands(devices, joint, direction, age):
    robot, keyboard, path = devices
    path.write_text(json.dumps(dict(joint=joint, direction=direction, time=time.time() - age)))
    assert robot.get_observation() == keyboard.get_action()


def test_keyboard_clips_to_joint_limits_and_teleop_delta(devices):
    robot, keyboard, path = devices
    keyboard.config.max_delta = 0.05
    robot.motors["joint_1"].position = 0.98
    path.write_text(json.dumps(dict(joint=0, direction=1, time=time.time())))
    robot.get_observation()
    assert keyboard.get_action()["joint_1.pos"] == 1.0
    # 与工作台一样原子替换，避免同一时钟刻度内等长写入被识别为同一条指令。
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(dict(joint=2, direction=-1, time=time.time())))
    pending.replace(path)
    robot.get_observation()
    assert keyboard.get_action()["joint_3.pos"] == pytest.approx(-0.05)


def test_hybrid_gripper_moves_one_step_per_command(tmp_path):
    from ilbench.hardware.dm_arm.teleoperator import DMLeader

    path = tmp_path / "gripper.txt"
    leader = DMLeader(DMLeaderConfig(
        port="fake", has_gripper=False, gripper_command_file=str(path), gripper_step=0.1,
        calibration_dir=tmp_path,
    ))
    for command, expected in (("close", 0.1), ("toggle", 0.2), ("open", 0.1)):
        path.write_text(command)
        leader._poll_gripper_command()
        leader._poll_gripper_command()
        assert leader._gripper_cmd == pytest.approx(expected)


def test_keyboard_requires_current_frame_and_safety(devices):
    robot, keyboard, _ = devices
    robot.get_observation()
    _, current, safety = keyboard.frame
    keyboard.frame = (time.monotonic() - 1, current, safety)
    with pytest.raises(RuntimeError, match="超时"):
        keyboard.get_action()
    robot.safety = None
    robot.get_observation()
    with pytest.raises(RuntimeError, match="安全限位"):
        keyboard.get_action()


@pytest.mark.parametrize("mode", ["leader", "hybrid", "keyboard"])
def test_lerobot_parses_record_command_without_opening_hardware(monkeypatch, mode):
    import sys

    from lerobot.configs import parser
    from lerobot.scripts.lerobot_record import RecordConfig
    from ilbench.config import load
    from ilbench.data.record import build_record_args

    @parser.wrap()
    def parse_only(cfg: RecordConfig):
        return cfg

    args = build_record_args(load([f"teleop.mode={mode}"]))
    monkeypatch.setattr(sys, "argv", args[2:])
    cfg = parse_only()
    assert not cfg.dataset.push_to_hub
    assert isinstance(cfg.teleop, DMKeyboardConfig if mode == "keyboard" else DMLeaderConfig)
    if mode != "keyboard":
        from ilbench.hardware.dm_arm.params import follow_lead_limits

        config = load([])
        assert cfg.teleop.record_caps == follow_lead_limits(config)
        assert cfg.teleop.leader_timeout_s == config.teleop.leader_timeout_s
        assert cfg.teleop.startup_max_error_rad == config.teleop.startup_max_error_rad


def test_record_session_reuses_camera_and_disables_without_next_frame(devices, tmp_path, monkeypatch):
    from lerobot.scripts import lerobot_record
    from ilbench.config import load
    from ilbench.runtime.record_session import RecordSession, STOPPED, frame_path, current_session
    import numpy as np

    robot, _, _ = devices
    session = RecordSession(tmp_path, load([]))
    robot.recording = session
    session.follower = robot
    disabled = []
    robot.bus.disable = lambda motor: disabled.append(motor)
    robot.bus.close = lambda: None
    frame = np.zeros((20, 30, 3), dtype=np.uint8)
    robot.cameras = {'cam': SimpleNamespace(is_connected=True, async_read=lambda: frame,
                                            read_latest=lambda: frame, disconnect=lambda: None)}

    def fake_main():
        assert current_session.get() is session
        robot.get_observation()
        path = frame_path(tmp_path, 'cam')
        deadline = time.monotonic() + 3
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert path.read_bytes().startswith(b'\xff\xd8')
        (tmp_path / 'disable').touch()
        while robot.bus and time.monotonic() < deadline:
            time.sleep(0.01)
        assert robot.bus is None

    monkeypatch.setattr(lerobot_record, 'main', fake_main)
    assert session.run(['python', '-m', 'record']) == STOPPED
    assert len(disabled) == 7
    assert current_session.get() is None
    assert not frame_path(tmp_path, 'cam').exists()
