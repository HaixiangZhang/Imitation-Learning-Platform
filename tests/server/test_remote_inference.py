import pytest
from fastapi.testclient import TestClient

from ilbench.config import wrap
from ilbench.server.api import routes_inference
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'
CONFIG_REMOTE = {'url': 'http://cfg:8000/predict', 'token': 'cfg-token', 'timeout_s': 3.0}


class FakeClient:
    instances = []

    def __init__(self, url, token='', timeout_s=10.0):
        self.url = url
        self.token = token
        self.timeout_s = timeout_s
        self.observations = None
        FakeClient.instances.append(self)

    def ping(self):
        return {'ok': True, 'status': 200, 'latency_ms': 1.5, 'message': 'ok'}

    def predict(self, observations):
        self.observations = observations
        return {'ok': True, 'action': [0.1, 0.2], 'latency_ms': 2.5, 'message': 'ok',
                'raw': {'action': [0.1, 0.2]}}


@pytest.fixture(autouse=True)
def fake_client(monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(routes_inference, 'RemoteClient', FakeClient)


def client_for(tmp_path, monkeypatch, remote=None):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    config = wrap({'remote': remote if remote is not None else CONFIG_REMOTE})
    monkeypatch.setattr(routes_inference, 'load', lambda args: config)
    return TestClient(create_app(service), base_url=BASE_URL)


def test_ping_falls_back_to_config(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)

    response = client.post('/api/inference/remote/ping', json={})

    assert response.status_code == 200
    assert response.json() == {'ok': True, 'status': 200, 'latency_ms': 1.5, 'message': 'ok'}
    used = FakeClient.instances[0]
    assert (used.url, used.token, used.timeout_s) == ('http://cfg:8000/predict', 'cfg-token', 3.0)


def test_ping_body_overrides_config(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)

    response = client.post(
        '/api/inference/remote/ping',
        json={'url': 'http://other:9000/health', 'token': 'body-token', 'timeout_s': 1.5},
    )

    assert response.status_code == 200
    used = FakeClient.instances[0]
    assert (used.url, used.token, used.timeout_s) == ('http://other:9000/health', 'body-token', 1.5)


def test_ping_without_url_returns_400(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch, remote={'url': None})

    response = client.post('/api/inference/remote/ping', json={})

    assert response.status_code == 400
    assert 'remote.url' in response.json()['error']
    assert FakeClient.instances == []


def test_predict_forwards_observations(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)

    response = client.post(
        '/api/inference/remote/predict',
        json={'observations': {'state': [0.1, 0.2], 'images': {}}},
    )

    assert response.status_code == 200
    assert response.json()['action'] == [0.1, 0.2]
    assert response.json()['raw'] == {'action': [0.1, 0.2]}
    assert FakeClient.instances[0].observations == {'state': [0.1, 0.2], 'images': {}}


def test_predict_without_url_returns_400(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch, remote={'url': None})

    response = client.post('/api/inference/remote/predict', json={'observations': {}})

    assert response.status_code == 400
    assert 'remote.url' in response.json()['error']


def test_predict_rejects_invalid_timeout(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)

    response = client.post(
        '/api/inference/remote/predict', json={'observations': {}, 'timeout_s': 0}
    )

    assert response.status_code == 422


def test_capture_uses_one_read_only_observation(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    sample = {'state': [0.1] * 7, 'images': {'wrist': 'fake-jpeg'}}
    monkeypatch.setattr(routes_inference, 'read_observation', lambda config: sample)
    response = client.post('/api/inference/remote/predict', json={'capture': True, 'url': 'http://other'})
    assert response.status_code == 200
    assert FakeClient.instances[-1].observations == sample
    assert FakeClient.instances[-1].token == ''
    conflict = client.post('/api/inference/remote/predict', json={'capture': True, 'observations': sample})
    assert conflict.status_code == 400


def test_remote_launch_confirmation_and_secret_isolation(tmp_path):
    from unittest.mock import Mock
    from ilbench.config import load, snapshot

    runner = Mock()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    client = TestClient(create_app(service), base_url=BASE_URL)
    token = 'fixture-private-value'
    payload = {'action': 'remote', 'overrides': {'remote.url': 'http://fake/predict'},
               'remote_token': token, 'execute_remote': True}
    assert client.post('/api/launch', json=payload).status_code == 400
    assert client.post('/api/launch', json={**payload, 'confirm': 'true'}).status_code == 422
    runner.start.assert_not_called()
    result = client.post('/api/launch', json={**payload, 'confirm': True})
    assert result.status_code == 200
    job = result.json()
    assert 'inference.execute=true' in job['command']
    assert 'inference.confirm_execute=true' in job['command']
    assert runner.start.call_args.kwargs['remote_token'] == token
    assert token not in result.text
    assert token not in (service.store.folder(job['id']) / 'job.json').read_text()
    assert token not in client.get('/api/jobs').text
    config = load(job['command'][4:])
    config.remote.token = config.stream.ingest_token = config.stream.remote.token = token
    assert token not in (snapshot(config) / 'config.yaml').read_text()
    assert config.remote.token == token


def test_remote_dry_run_and_protected_fields(tmp_path):
    from unittest.mock import Mock

    runner = Mock()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    client = TestClient(create_app(service), base_url=BASE_URL)
    body = {'action': 'remote', 'overrides': {'remote.url': 'http://fake/predict'}}
    for key in ('remote.token', '+remote.token', 'inference.execute', '+inference.confirm_execute'):
        for endpoint in ('launch', 'command', 'validate'):
            response = client.post('/api/' + endpoint, json={**body, 'overrides': {key: 'private-value'}})
            assert response.status_code == 400
            assert 'private-value' not in response.text
    job = client.post('/api/launch', json=body).json()
    assert 'inference.execute=false' in job['command']
    assert 'inference.confirm_execute=false' in job['command']
