"""配置跨字段校验：错误在加载/校验阶段暴露，且不触碰串口与相机。"""

import copy
import shutil

import pytest

from conftest import camera_name
from ilbench.config import load
from ilbench.config.loader import validate
from ilbench.config.validation import ConfigValidationError, collect_errors
from ilbench.paths import CONFIG_DIR

POLICIES = ('bc', 'act', 'smolvla', 'pi05', 'groot_n15')
CAMERA = camera_name()


def baseline():
    return copy.deepcopy(load(['policy=bc']))


def paths_of(config):
    return [error['path'] for error in collect_errors(config)]


@pytest.mark.parametrize('name', POLICIES)
def test_shipped_configs_pass_validation(name):
    config = load(['policy=' + name])
    assert validate(config) is None
    assert collect_errors(config) == []


def test_training_settings_still_rejected_first():
    config = baseline()
    config['train']['steps'] = 0
    with pytest.raises(ValueError, match='invalid training settings'):
        validate(config)


def test_missing_policy_group_is_rejected():
    config = baseline()
    config.pop('policy')
    with pytest.raises(ConfigValidationError, match='policy'):
        validate(config)
    assert paths_of(config) == ['policy']


def test_camera_devices_must_match_keys():
    config = baseline()
    config['camera']['keys'] = ['observation.images.front']
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == ['camera.devices']
    assert "observation.images." in errors[0]['message']
    with pytest.raises(ConfigValidationError, match='camera.keys'):
        validate(config)


def test_camera_device_fps_must_match_record_fps():
    config = baseline()
    config['camera']['devices'][CAMERA]['fps'] = 25
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == [f'camera.devices.{CAMERA}.fps']
    assert errors[0]['value'] == 25
    assert errors[0]['expected'] == 'record.fps=30'


def test_record_fps_override_is_caught_on_load():
    with pytest.raises(ValueError, match='record.fps=24'):
        load(['policy=bc', 'record.fps=24'])


def test_robot_and_teleoperator_ports_must_differ():
    config = baseline()
    config['teleoperator']['args']['port'] = config['robot']['args']['port']
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == ['teleoperator.args.port']
    assert config['robot']['args']['port'] in errors[0]['message']


def test_plugin_mismatch_is_rejected():
    config = baseline()
    config['teleoperator']['plugin'] = 'ilbench.hardware.other'
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == ['teleoperator.plugin']


def test_safety_limits_must_match_action_dim():
    config = baseline()
    config['safety']['max_delta'] = [0.1] * 6
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == ['safety.max_delta']
    assert errors[0]['expected'].startswith('7 values')


def test_safety_limits_must_be_complete():
    config = baseline()
    config['safety']['lower'] = []
    errors = collect_errors(config)
    assert [error['path'] for error in errors] == ['safety.lower']
    assert 'has 0 values' in errors[0]['message']


def test_empty_safety_group_is_allowed():
    assert collect_errors(load(['policy=bc', 'safety=default'])) == []


def test_errors_are_structured():
    config = baseline()
    config['teleoperator']['args']['port'] = config['robot']['args']['port']
    error = collect_errors(config)[0]
    assert set(error) == {'path', 'value', 'expected', 'message'}
    assert error['value'] == config['robot']['args']['port']


def test_validate_api_reports_cross_field_errors(tmp_path):
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient

    from ilbench.server.app import create_app
    from ilbench.server.jobs.runner import Runner
    from ilbench.server.jobs.store import JobStore
    from ilbench.server.services.job_service import JobService

    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url="http://127.0.0.1")
    response = client.post(
        '/api/validate',
        json={'policy': 'bc', 'overrides': {'record.fps': 24}},
    )
    assert response.status_code == 400
    assert 'record.fps=24' in response.json()['error']
    assert f'camera.devices.{CAMERA}.fps' in response.json()['error']


def test_preview_reuses_the_same_validation(tmp_path, monkeypatch):
    from ilbench.server.services import config_editor_service

    configs = tmp_path / 'configs'
    shutil.copytree(CONFIG_DIR, configs)
    monkeypatch.setattr(config_editor_service, 'CONFIG_DIR', configs)

    record = (configs / 'record' / 'default.yaml').read_text()
    broken = record.replace('fps: 30', 'fps: 24')
    with pytest.raises(ValueError, match='record.fps=24'):
        config_editor_service.preview('bc', {'configs/record/default.yaml': broken})
