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
