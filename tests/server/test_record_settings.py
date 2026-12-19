from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import record_settings_service as settings
from ilbench.server.services.job_service import JobService

URL = '/api/record/settings'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, '_SETTINGS', tmp_path / 'var' / 'record_settings.json')
    service = JobService(store=JobStore(tmp_path / 'jobs'))
    return TestClient(create_app(service), base_url='http://127.0.0.1')


def test_save_restore_and_clear_record_overrides(client):
    original = client.get('/api/config').json()
    state = client.get(URL).json()
    assert state['values'] == {}
    assert not settings._SETTINGS.exists()
    default = original['task']['instruction']
    for instruction, name in [('拾取', 'pick'), ('放下', 'place'), ('拾取', 'pick')]:
        changes = {
            'task.instruction': instruction, 'record.dataset_name': name, 'dataset.root': None,
            'record.episodes': 3, 'teleop.mode': 'hybrid', 'record.resume': False,
        }
        response = client.post(URL, json={'revision': state['revision'], 'changes': changes})
        assert response.status_code == 200
        state = response.json()
        assert state == client.get(URL).json()
        assert state['values'] == changes
    assert state['history']['instructions'] == ['拾取', '放下', default]
    assert state['history']['dataset_names'] == ['pick', 'place']
    restored = client.post(URL, json={'revision': state['revision'], 'changes': {}}).json()
    assert restored['values'] == {}
    assert restored['history']['dataset_names'] == ['pick', 'place']
    assert restored['history']['instructions'][0] == default
    assert client.get('/api/config').json() == original


@pytest.mark.parametrize('changes', [
    {'confirm': True}, {'teleop.execute': True}, {'teleop.mode': 'invalid'},
    {'record.dataset_name': '../x', 'dataset.root': None},
    {'record.dataset_name': 'pick', 'dataset.root': 'data/pick'},
    {'record.resume': 'false'}, {'record.episodes': 0}, {'record.fps': True},
    {'task.instruction': '   '}, {'robot.args': {'token': 'test-private-value'}},
    {'camera.devices': {'cam': 1}}, {'camera.keys': [None]},
])
def test_reject_invalid_changes_without_altering_history(client, changes):
    state = client.get(URL).json()
    response = client.post(URL, json={'revision': state['revision'], 'changes': changes})
    assert response.status_code == 400
    assert 'test-private-value' not in response.text
    assert client.get(URL).json() == state
    assert not settings._SETTINGS.exists()


def test_parallel_saves_detect_stale_revision(client):
    revision = client.get(URL).json()['revision']

    def post(instruction):
        return client.post(URL, json={'revision': revision, 'changes': {'task.instruction': instruction}})

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(post, ['一', '二']))
    assert sorted(response.status_code for response in replies) == [200, 409]
    assert client.get(URL).json() == next(response.json() for response in replies if response.is_success)


def test_failed_replace_preserves_settings(client, monkeypatch):
    state = client.get(URL).json()
    saved = settings.save(state['revision'], {'record.episodes': 7})

    def fail_replace(self, target):
        raise OSError('disk failure')

    monkeypatch.setattr(Path, 'replace', fail_replace)
    with pytest.raises(OSError, match='disk failure'):
        settings.save(saved['revision'], {'record.episodes': 8})
    assert settings.read() == saved


def test_delete_history_persists_clears_saved_value_and_protects_revision(client):
    endpoint = '/api/record/history/delete'
    initial = client.get(URL).json()
    saved = settings.save(initial['revision'], {
        'task.instruction': '摘番茄', 'record.dataset_name': 'tomato_01', 'dataset.root': None,
        'record.resume': True, 'record.episodes': 7,
    })
    for field, key, value in [('task.instruction', 'instructions', '摘番茄'),
                              ('record.dataset_name', 'dataset_names', 'tomato_01')]:
        body = {'field': field, 'value': value, 'revision': saved['revision']}
        assert client.post(endpoint, json=body).status_code == 400
        body['confirm'] = True
        saved = client.post(endpoint, json=body).json()
        assert value not in saved['history'][key]
        assert not saved['values'][field]
        assert saved['values']['record.episodes'] == 7
        assert client.post(endpoint, json=body).status_code == 409
        assert saved == client.get(URL).json()
    assert saved['values']['record.resume'] is False
    default = initial['history']['instructions'][0]
    response = client.post(endpoint, json={'revision': saved['revision'], 'field': 'task.instruction',
                                           'confirm': True, 'value': default})
    assert response.is_success
    assert client.get(URL).json()['history']['instructions'] == []
    assert client.get('/api/config').json()['task']['instruction'] == default
