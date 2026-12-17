import base64
import json

import pytest

from ilbench.config import load
from ilbench.runtime import rollout as rollout_module
from ilbench.runtime.rollout import rollout

from conftest import camera_key, camera_name

JOINTS = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')
FRAME = b'\xff\xd8\xff\xd9'


class FakeArm:
    def __init__(self, state=None):
        self.state = list(state or [0.0] * len(JOINTS))
        self.sent = []
        self.disconnected = False

    def get_observation(self):
        observation = {f'{name}.pos': value for name, value in zip(JOINTS, self.state)}
        observation[camera_name()] = FRAME
        return observation

    def send_action(self, action):
        self.sent.append(action)
        self.state = [action[f'{name}.pos'] for name in JOINTS]
        return action

    def disconnect(self):
        self.disconnected = True


@pytest.fixture
def arm(monkeypatch):
    fake = FakeArm()
    opened = []

    def open_arm(config, *, read_only):
        opened.append(read_only)
        return fake

    monkeypatch.setattr(rollout_module, '_open_arm', open_arm)
    monkeypatch.setattr(rollout_module, '_joint_names', lambda: JOINTS)
    fake.opened = opened
    return fake


def config_for(tmp_path):
    return load([f'logging.output={tmp_path}', 'inference.max_steps=2'])


def test_dry_run_records_actions_without_sending(tmp_path, arm):
    config = config_for(tmp_path)
    seen = []

    def policy(observations):
        seen.append(observations)
        return [0.05] * len(JOINTS)

    report = rollout(policy, config, steps=2)

    assert arm.opened == [True]
    assert report['executed'] is False
    assert report['steps'] == 2
    assert len(report['latencies']) == 2
    assert arm.sent == []
    assert arm.disconnected is True
    assert seen[0]['state'] == [0.0] * len(JOINTS)
    assert seen[0]['images'] == {
        camera_key(): base64.b64encode(FRAME).decode('ascii')
    }
    written = json.loads((tmp_path / 'predictions.json').read_text())
    assert written['steps'] == 2
    assert written['executed'] is False
    assert written['actions'] == report['actions']


def test_execute_requires_explicit_confirm(tmp_path, arm):
    config = config_for(tmp_path)

    with pytest.raises(ValueError, match='confirm'):
        rollout(lambda observations: [0.0] * len(JOINTS), config, steps=1, execute=True)

    assert arm.opened == []
    assert not (tmp_path / 'predictions.json').exists()


def test_execute_clips_actions_to_safety_limits(tmp_path, arm):
    config = config_for(tmp_path)

    report = rollout(
        lambda observations: [99.0] * len(JOINTS),
        config,
        steps=2,
        execute=True,
        confirm=True,
    )

    assert arm.opened == [False]
    assert report['executed'] is True
    assert len(arm.sent) == 2
    # safety.max_delta=0.1：即使策略输出 99，单步也只能走 0.1。
    assert report['actions'][0] == pytest.approx([0.1] * len(JOINTS))
    assert arm.sent[0]['joint_1.pos'] == pytest.approx(0.1)
    assert arm.sent[0]['gripper.pos'] == pytest.approx(0.1)
    assert json.loads((tmp_path / 'predictions.json').read_text())['executed'] is True


def test_policy_output_must_match_action_dimension(tmp_path, arm):
    config = config_for(tmp_path)

    with pytest.raises(ValueError, match='策略输出'):
        rollout(lambda observations: [0.0, 0.0], config, steps=1)

def test_single_observation_is_read_only_and_always_released(tmp_path, arm):
    config = config_for(tmp_path)
    assert rollout_module.read_observation(config)['state'] == arm.state
    assert arm.opened == [True]
    assert arm.disconnected and not arm.sent
    arm.disconnected = False
    config.remote['image_keys'] = ['observation.images.missing']
    with pytest.raises(ValueError, match='missing'):
        rollout_module.read_observation(config)
    assert arm.disconnected

def test_clipped_boundary_passes_driver_safety_check(tmp_path):
    import numpy as np
    from ilbench.runtime.safety import Safety

    safety = Safety(config_for(tmp_path).safety)
    current = np.full(7, 0.2)
    clipped = rollout_module._clip(np.full(7, 0.9), current, safety)
    safety.check(clipped, current)
    with pytest.raises(ValueError, match='unsafe action'):
        safety.check(clipped + 1e-6, current)
