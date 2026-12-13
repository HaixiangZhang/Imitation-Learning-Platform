import hashlib
import json

import pytest

from ilbench import result
from ilbench.config import load


def make_config(tmp_path):
    return load([f'logging.output={tmp_path}'])


def read(path):
    return json.loads(path.read_text())


def test_payload_keeps_contract_fields_and_omits_empty():
    data = result.payload('train', 'success', 'done', metrics={'steps': 2})
    assert data['schema_version'] == 1
    assert data['action'] == 'train'
    assert data['metrics'] == {'steps': 2}
    assert 'artifacts' not in data
    assert 'quality' not in data
    assert 'split' not in data


def test_payload_rejects_unknown_action_and_status():
    with pytest.raises(ValueError):
        result.payload('unknown', 'success', 'x')
    with pytest.raises(ValueError):
        result.payload('train', 'running', 'x')


def test_artifact_rejects_unknown_kind():
    assert result.artifact('quality', '/tmp/quality.json')['kind'] == 'json'
    with pytest.raises(ValueError):
        result.artifact('weights', '/tmp/bc.pt', 'binary')


def test_write_adds_config_hash_and_versions(tmp_path):
    c = make_config(tmp_path)
    path = result.write(c, result.payload('inspect', 'success', 'ok'))
    data = read(path)
    assert path.name == 'result.json'
    assert data['config']['path'].endswith('config.yaml')
    assert data['config']['hash'] == hashlib.sha256(
        (tmp_path / 'config.yaml').read_bytes()
    ).hexdigest()
    assert data['versions']['python']
    assert data['versions']['ilbench']
    assert not (tmp_path / 'result.json.tmp').exists()


def test_write_overwrites_previous_result_atomically(tmp_path):
    c = make_config(tmp_path)
    result.failed(c, 'train', RuntimeError('boom'))
    path = result.write(c, result.payload('train', 'success', 'done'))
    assert read(path)['status'] == 'success'
    assert not (tmp_path / 'result.json.tmp').exists()


def test_failed_records_error_message(tmp_path):
    c = make_config(tmp_path)
    data = read(result.failed(c, 'evaluate', ValueError('explicit boolean trial outcomes required')))
    assert data['action'] == 'evaluate'
    assert data['status'] == 'failed'
    assert 'explicit boolean' in data['summary']


def test_quality_field_compresses_report(tmp_path):
    report = {
        'ok': False,
        'episodes': {'count': 3},
        'errors': ['bad action'],
        'warnings': ['video check skipped', 'gap ratio'],
        'fingerprint': 'ff',
    }
    assert result.quality_field(report) == {
        'ok': False,
        'errors': 1,
        'warnings': 2,
        'episodes': 3,
        'fingerprint': 'ff',
    }


def test_dataset_field_resolves_configured_root(tmp_path):
    c = load([f'logging.output={tmp_path}', 'dataset.root=data/demo'])
    field = result.dataset_field(c, 'abc')
    assert field['root'].endswith('data/demo')
    assert field['fingerprint'] == 'abc'
