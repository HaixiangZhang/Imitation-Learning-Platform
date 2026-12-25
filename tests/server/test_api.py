import json
import logging
import time

import pytest
from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


BASE_URL = 'http://127.0.0.1'


def client_for(tmp_path, raise_server_exceptions=True):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(
        create_app(service),
        base_url=BASE_URL,
        raise_server_exceptions=raise_server_exceptions,
    )


def test_studio_entry_revalidated_and_missing_asset_is_404(tmp_path, monkeypatch):
    monkeypatch.setenv('STUDIO_STATIC_DIR', str(tmp_path))
    (tmp_path / 'index.html').write_text('studio')
    client = client_for(tmp_path)
    for path in ['/', '/index.html', '/jobs?id=latest']:
        assert client.get(path).headers['cache-control'] == 'no-cache'
    assert client.get('/assets/JobsView-old.js').status_code == 404


def test_config_and_validation(tmp_path):
    client = client_for(tmp_path)
    assert client.get('/api/health').json() == {'ok': True}

    policies = client.get('/api/policies').json()
    assert 'bc' in policies and 'act' in policies

    config = client.get('/api/config', params={'policy': 'act'}).json()
    assert config['policy']['name'] == 'act'

    validated = client.post(
        '/api/validate',
        json={'policy': 'bc', 'overrides': {'train.steps': 2}},
    )
    assert validated.status_code == 200
    assert validated.json()['train']['steps'] == 2


def test_protected_field_is_rejected(tmp_path):
    client = client_for(tmp_path)
    response = client.post(
        '/api/validate',
        json={'policy': 'bc', 'overrides': {'policy.plugin': 'ilbench.policies.act:Plugin'}},
    )
    assert response.status_code == 400
    assert 'Protected field' in response.json()['error']


def test_command_display(tmp_path):
    client = client_for(tmp_path)
    response = client.post(
        '/api/command',
        json={'action': 'train', 'policy': 'bc', 'overrides': {'train.steps': 2}},
    )
    assert response.status_code == 200
    data = response.json()
    assert data['display'].startswith('ilbench train policy=bc')
    assert 'train.steps=2' in data['display']
    assert data['argv'][-1] == 'train.steps=2'
    assert data['multiline'].splitlines() == ['ilbench train ' + chr(92), '  policy=bc ' + chr(92), '  train.steps=2']


def test_terminal_requires_available_emulator(tmp_path, monkeypatch):
    monkeypatch.setattr('shutil.which', lambda name: None)
    client = client_for(tmp_path)
    response = client.post('/api/terminal', json={'action': 'train'})
    assert response.status_code == 400
    assert '终端' in response.json()['error']


def test_dataset_preview(tmp_path):
    root = tmp_path / 'dataset'
    (root / 'meta').mkdir(parents=True)
    (root / 'meta' / 'info.json').write_text(json.dumps({
        'total_episodes': 3,
        'total_frames': 90,
        'fps': 30,
        'robot_type': 'dm_arm',
        'features': {'observation.images.top': {'dtype': 'video', 'shape': [480, 640, 3]}},
    }))
    (root / 'meta' / 'tasks.jsonl').write_text('{"task": "pick"}\n')
    (root / 'data').mkdir()

    client = client_for(tmp_path)
    data = client.post(
        '/api/dataset/preview', json={'policy': 'bc', 'root': str(root)}
    ).json()

    assert data['exists'] is True
    assert data['stats'][0] == {'label': 'episodes', 'value': '3'}
    assert data['features'][0]['key'] == 'observation.images.top'
    assert data['tasks'] == ['pick']
    assert [node['name'] for node in data['tree']] == ['data', 'meta']


def test_terminal_websocket_rejects_remote_origin(tmp_path):
    client = client_for(tmp_path)
    with pytest.raises(Exception):
        with client.websocket_connect(
            '/api/terminal/ws', headers={'origin': 'https://example.com'}
        ) as socket:
            socket.receive_text()


def test_dataset_scan_without_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr('ilbench.server.api.routes_data.DATA_DIR', tmp_path / 'missing')
    client = client_for(tmp_path)
    data = client.get('/api/dataset/scan').json()
    assert data['exists'] is False
    assert data['datasets'] == []


def test_dataset_scan_finds_dataset(tmp_path, monkeypatch):
    data_dir = tmp_path / 'data'
    root = data_dir / 'recordings' / 'pick_place'
    (root / 'meta').mkdir(parents=True)
    (root / 'meta' / 'info.json').write_text(
        json.dumps({'total_episodes': 2, 'total_frames': 6})
    )
    monkeypatch.setattr('ilbench.server.api.routes_data.DATA_DIR', data_dir)

    client = client_for(tmp_path)
    data = client.get('/api/dataset/scan').json()
    assert data['exists'] is True
    entry = data['datasets'][0]
    assert entry['name'] == 'pick_place'
    assert entry['episodes'] == 2
    assert entry['path'].endswith('data/recordings/pick_place')


def test_artifacts_summary(tmp_path):
    client = client_for(tmp_path)
    data = client.get('/api/artifacts').json()
    assert set(data) >= {'dataset', 'weights', 'jobs', 'configs'}
    assert data['weights']['path'] == 'outputs/train'
    assert isinstance(data['weights']['count'], int)


def test_dataset_preview_missing_root(tmp_path):
    client = client_for(tmp_path)
    data = client.post(
        '/api/dataset/preview', json={'policy': 'bc', 'root': str(tmp_path / 'nope')}
    ).json()
    assert data['exists'] is False
    assert data['message']


def test_launch_evaluate(tmp_path):
    client = client_for(tmp_path)
    trials = tmp_path / 'trials.json'
    trials.write_text('[{"success": true}, {"success": false}]')

    response = client.post(
        '/api/launch',
        json={'action': 'evaluate', 'policy': 'bc', 'trials': str(trials)},
    )
    assert response.status_code == 200
    job = response.json()

    detail = {}
    for _ in range(100):
        detail = client.get('/api/detail', params={'id': job['id']}).json()
        if detail['job']['status'] != 'running':
            break
        time.sleep(0.05)

    assert detail['job']['status'] == 'completed'
    assert '0.5' in detail['log']


def test_gripper_command_writes_file(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    target = tmp_path / 'gripper.txt'
    service.store.write({
        'id': 'abc123',
        'action': 'record',
        'policy': 'bc',
        'status': 'running',
        'created': 1.0,
        'command': ['python', '-m', 'ilbench.data.record'],
        'output': str(tmp_path / 'output'),
        'gripper': str(target),
    })
    service.runner._active['abc123'] = object()

    client = TestClient(create_app(service), base_url=BASE_URL)
    response = client.post('/api/jobs/abc123/gripper', json={'command': 'close'})
    assert response.status_code == 200
    assert response.json()['ok'] is True
    assert target.read_text().strip() == 'close'

    assert client.post('/api/jobs/missing/gripper', json={'command': 'open'}).status_code == 404


def test_gripper_requires_record_job(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    service.store.write({
        'id': 'train001',
        'action': 'train',
        'policy': 'bc',
        'status': 'completed',
        'created': 1.0,
        'command': ['python', '-m', 'ilbench.train'],
        'output': str(tmp_path / 'output'),
    })

    client = TestClient(create_app(service), base_url=BASE_URL)
    response = client.post('/api/jobs/train001/gripper', json={'command': 'open'})
    assert response.status_code == 400
    assert '夹爪' in response.json()['error']


def test_validation_error_returns_field_details(tmp_path):
    client = client_for(tmp_path)
    response = client.post('/api/launch', json={'action': 'unknown'})
    assert response.status_code == 422
    data = response.json()
    assert data['error'] == 'Invalid request'
    assert data['errors'][0]['loc'] == ['body', 'action']
    assert data['errors'][0]['type']


def test_unexpected_error_returns_request_id_without_message(tmp_path, monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError('secret internal detail')

    monkeypatch.setattr('ilbench.server.api.routes_jobs.build_command', boom)
    client = client_for(tmp_path, raise_server_exceptions=False)

    with caplog.at_level(logging.ERROR, logger='ilbench.server'):
        response = client.post('/api/command', json={'action': 'train'})

    assert response.status_code == 500
    data = response.json()
    assert data['error'] == 'Internal server error'
    assert 'secret internal detail' not in response.text
    assert data['request_id'] in caplog.text


def test_non_local_host_is_rejected(tmp_path):
    client = client_for(tmp_path)
    assert client.get('/api/health').status_code == 200
    rejected = client.get('/api/health', headers={'host': 'evil.example'})
    assert rejected.status_code == 400


def test_detail_reports_missing_and_corrupt_records(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    folder = service.store.folder('broken')
    folder.mkdir(parents=True)
    (folder / 'job.json').write_text('{"id": "broken",')
    client = TestClient(create_app(service), base_url=BASE_URL, raise_server_exceptions=False)

    assert client.get('/api/detail', params={'id': 'missing'}).status_code == 404
    assert client.get('/api/jobs').json() == []

    broken = client.get('/api/detail', params={'id': 'broken'})
    assert broken.status_code == 500
    assert broken.json()['request_id']




def test_delete_only_confirmed_current_scanned_dataset(tmp_path, monkeypatch):
    from ilbench.server.api import routes_data

    data = tmp_path / 'data'
    root = data / 'recordings' / 'tomato_01'
    outside = tmp_path / 'outside'
    for folder in (root, outside):
        (folder / 'meta').mkdir(parents=True)
        (folder / 'meta/info.json').write_text('{"total_episodes": 0}')
    (data / 'link').symlink_to(outside, target_is_directory=True)
    (root / 'linked').symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(routes_data, 'DATA_DIR', data)
    monkeypatch.setattr(routes_data, 'PROJECT_ROOT', tmp_path)
    client = client_for(tmp_path)
    url = '/api/dataset/delete'

    def payload():
        entry, = client.get('/api/dataset/scan').json()['datasets']
        return {'path': entry['path'], 'revision': entry['delete_revision'], 'confirm': True}

    body = payload()
    assert client.post(url, json={**body, 'confirm': False}).status_code == 400
    for bad in ['data', 'data/recordings', 'data/link', 'data/../outside', str(outside), str(root)]:
        assert client.post(url, json={**body, 'path': bad}).status_code == 409
    (root / 'meta/info.json').write_text('{"total_episodes": 1}')
    assert client.post(url, json=body).status_code == 409
    assert root.is_dir()
    body = payload()
    with monkeypatch.context() as patch:
        patch.setattr(client.app.state.jobs, 'list', lambda **kwargs: [{'status': 'running'}])
        assert client.post(url, json=body).status_code == 409
    assert client.post(url, json=body).is_success
    assert not root.exists() and (outside / 'meta/info.json').is_file()
    assert client.get('/api/dataset/scan').json()['datasets'] == []
    assert client.post(url, json=body).status_code == 409
