"""离线验证 LeRobot 采集回路，不连接电机、相机或启动真实作业。"""

from types import SimpleNamespace
import time

import pytest

from ilbench.config import load
from ilbench.data.record import validate_record
from ilbench.hardware.dm_arm.params import camera_devices
from ilbench.runtime.safety import Safety


def test_safety_names_all_failed_axes_and_values():
    guard = Safety(load([]).safety)
    with pytest.raises(ValueError, match=r'unsafe action: joint_1 当前=0.5，目标=1.*max_delta=0.1.*gripper 当前=0，目标=0.8'):
        guard.check([1, 0, 0, 0, 0, 0, 0.8], [0.5, 0, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match=r'joint_4 当前=0，目标=nan'):
        guard.check([0, 0, 0, float('nan'), 0, 0, 0], [0] * 7)


def test_opencv_aliases_cannot_reopen_one_camera(tmp_path):
    alias = tmp_path / 'alias'
    alias.symlink_to('/dev/video42')
    config = load([])
    camera = dict(width=640, height=480, fps=config.record.fps)
    config.camera['keys'] = ['observation.images.left', 'observation.images.right']
    for path in ['/dev/video42', str(alias), '42']:
        config.camera['devices'] = {
            'left': dict(camera, index_or_path=42), 'right': dict(camera, index_or_path=path),
        }
        with pytest.raises(ValueError, match='left 和 right 重复绑定'):
            camera_devices(config)
    config.camera['devices']['right']['index_or_path'] = 43
    assert set(camera_devices(config)) == {'left', 'right'}


def test_missing_safety_not_allowed_for_dm_follow():
    config = load([])
    config.safety.clear()
    with pytest.raises(ValueError, match='完整的 DM safety'):
        validate_record(config)


@pytest.fixture
def follow(tmp_path):
    pytest.importorskip('lerobot')
    from ilbench.hardware.dm_arm.config import DMFollowerConfig, DMLeaderConfig
    from ilbench.hardware.dm_arm.robot import DMFollower
    from ilbench.hardware.dm_arm.teleoperator import DMLeader

    path = tmp_path / 'gripper'
    path.write_text('open')
    config = load(['teleop.mode=hybrid'])
    from ilbench.data.record import _record_follow_args
    from ilbench.hardware.dm_arm.params import safety_limits

    leader = DMLeader(DMLeaderConfig(
        port='fake', calibration_dir=tmp_path, has_gripper=False, gripper_step=0.1,
        gripper_command_file=str(path), **_record_follow_args(config),
    ))
    raw = {name: 2048 for name in leader.bus.motors}
    leader.bus = SimpleNamespace(
        motors=leader.bus.motors, is_connected=False, set_baudrate=lambda _: None,
        connect=lambda **kw: setattr(leader.bus, 'is_connected', True),
        disconnect=lambda **kw: setattr(leader.bus, 'is_connected', False),
        sync_read=lambda **kw: raw.copy(), disable_torque=lambda: None, configure_motors=lambda: None,
    )
    robot = DMFollower(DMFollowerConfig(
        port='fake', calibration_dir=tmp_path, **safety_limits(config),
    ))
    sent = []
    robot.bus = SimpleNamespace(
        is_open=True, refresh_positions=lambda motors: None,
        control_pos_vel=lambda motor, target, velocity: sent.append(target),
        control_pos_force=lambda motor, target, velocity, force: sent.append(target),
    )
    robot.motors['gripper'].position = robot.config.gripper_closed_pos / 2
    leader.connect()
    try:
        yield leader, robot, raw, sent, path
    finally:
        leader.disconnect()
        robot.bus = None


def test_follow_limits_before_dataset_and_keeps_measured_gripper(follow):
    leader, robot, raw, sent, path = follow
    raw['joint_1'] += 100  # 0.153 rad，符合启动对齐阈值，但必须分步跟随。
    robot.get_observation()
    action = leader.get_action()
    assert action['joint_1.pos'] == pytest.approx(0.1)
    assert action['gripper.pos'] == pytest.approx(0.5)
    assert robot.send_action(action) == action
    assert sent[:6] == list(action.values())[:6]
    assert sent[-1] == pytest.approx(robot.config.gripper_closed_pos / 2)
    with pytest.raises(RuntimeError, match='本帧'):
        leader.get_action()
    path.write_text('close')
    raw['joint_1'] += 200
    robot.get_observation()
    action = leader.get_action()
    assert action['joint_1.pos'] == pytest.approx(0.1)
    assert action['gripper.pos'] == pytest.approx(0.6)
    robot.send_action(action)


def test_record_rejects_misalignment_before_first_command(follow):
    leader, robot, raw, sent, _ = follow
    raw['joint_2'] += 200
    robot.get_observation()
    with pytest.raises(ValueError, match='joint_2 当前=0 rad，目标=.*角差'):
        leader.get_action()
    assert not sent


def test_record_rejects_wraparound_and_stale_feedback(follow):
    leader, robot, raw, sent, _ = follow
    raw['joint_1'] += 100
    robot.get_observation()
    action = leader.get_action()
    leader._follow.deadline = time.monotonic() - 1
    with pytest.raises(TimeoutError, match='主从反馈超时'):
        robot.send_action(action)
    raw['joint_1'] = 0
    robot.get_observation()
    with pytest.raises(ValueError, match='joint_1 主臂角度跳变'):
        leader.get_action()
    assert not sent


@pytest.mark.parametrize('mode,has_gripper', [('leader', True), ('hybrid', False)])
def test_alignment_checked_before_lerobot_can_enable_motors(monkeypatch, tmp_path, mode, has_gripper):
    from ilbench.data import record
    from ilbench.hardware.dm_arm import teleop

    def reject(config):
        assert config.teleoperator.args.has_gripper is has_gripper
        raise ValueError('joint_4 对齐失败')

    monkeypatch.setattr(record, 'check_joint_feedback', lambda _: [])
    monkeypatch.setattr(record, 'preflight_ports', lambda _: None)
    monkeypatch.setattr(record.hub, 'disable', lambda _: None)
    monkeypatch.setattr(teleop, 'preflight_mapping', reject)
    monkeypatch.setattr(record.subprocess, 'run', lambda *a, **kw: pytest.fail('不应启动 LeRobot'))
    with pytest.raises(ValueError, match='joint_4 对齐失败'):
        record.main([f'teleop.mode={mode}', 'teleoperator.args.has_gripper=true', f'dataset.root={tmp_path}/data'])
    assert not (tmp_path / 'data').exists()


@pytest.mark.parametrize('stale,velocity,expected', [(False, 1.0, 0.18), (True, 1.0, 0.14), (False, -1.0, 0.14)])
def test_record_uses_setup_follow_rule_only_on_fresh_motion(follow, stale, velocity, expected):
    leader, robot, raw, sent, _ = follow
    raw['joint_1'] += 100
    robot.get_observation()
    robot.send_action(leader.get_action())
    raw['joint_1'] += 200
    motor = robot.motors['joint_1']
    motor.position, motor.velocity = 0.04, velocity
    robot.get_observation()
    state = leader._follow
    state.last_sample = (state.frame[0] - (3 if stale else 1) * state.period, state.last_sample[1])
    action = leader.get_action()
    assert action['joint_1.pos'] == pytest.approx(expected)
    assert robot.send_action(action) == action
    assert sent[7] == pytest.approx(expected)
    assert sent[7] - sent[0] <= 0.1


def test_record_rejects_substituted_follow_action(follow):
    leader, robot, raw, sent, _ = follow
    robot.get_observation()
    action = leader.get_action()
    action['joint_1.pos'] = 0.2
    with pytest.raises(ValueError, match='joint_1 采集目标被修改'):
        robot.send_action(action)
    assert not sent
