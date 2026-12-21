from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.services import connection_service

URL = '/api/inference/connection'


@pytest.fixture
def process(monkeypatch):
    calls = []

    def fake(command, **kwargs):
        proc = SimpleNamespace(returncode=None)
        proc.poll = lambda: proc.returncode
        proc.terminate = lambda: setattr(proc, 'returncode', -15)
        proc.wait = lambda timeout: proc.returncode
        calls.append((command, kwargs, proc))
        return proc

    monkeypatch.setattr(connection_service.subprocess, 'Popen', fake)
    return calls


def client():
    return TestClient(create_app(SimpleNamespace(list=lambda **kw: [], runner=SimpleNamespace(shutdown=lambda: None))),
                      base_url='http://127.0.0.1', client=('127.0.0.1', 50000))


def test_start_host_rejects_bad_origin_and_arguments(process, monkeypatch):
    monkeypatch.setenv('ILBENCH_REMOTE_TOKEN', 'ignored')
    with client() as api:
        body = dict(role='host', target='user@gpu')
        assert api.post(URL + '/start', json=body, headers={'origin': 'https://example.org'}).status_code == 403
        assert api.post(URL + '/start', json=dict(role='host', target='-N')).status_code == 400
        assert api.post(URL + '/start', json={**body, 'token': 'bad'}).status_code == 422
        assert not process
        started = api.post(URL + '/start', json=body).json()
        assert started['role'] == 'host' and started['running']
        command, kwargs, proc = process[0]
        assert command[0] == 'ssh' and command[-1] == body['target']
        assert 'BatchMode=yes' in command and 'StrictHostKeyChecking=yes' in command
        assert 'ILBENCH_REMOTE_TOKEN' not in kwargs['env']
        assert api.post(URL + '/start', json=body).status_code == 400
        assert api.post(URL + '/stop', json={'role': 'server'}).status_code == 400
        proc.returncode = 255
        failed = api.get(URL).json()
        assert not failed['running'] and failed['error']
        assert api.post(URL + '/start', json=body).json()['running']
        api.app.state.jobs.list = lambda **kw: ['remote']
        assert api.post(URL + '/stop', json={'role': 'host'}).status_code == 400
    assert process[-1][2].returncode == -15


def test_server_secret_only_in_child_environment(process, tmp_path):
    with client() as api:
        path = tmp_path / 'a b.pt'
        body = dict(role='server', token='private-value', checkpoint=str(path), policy='bc', device='cpu')
        assert api.post(URL + '/start', json=body).status_code == 400
        path.touch()
        assert api.post(URL + '/start', json={**body, 'token': 'a b'}).status_code == 400
        response = api.post(URL + '/start', json=body)
        assert response.json()['running'] and body['token'] not in response.text
        command, kwargs, proc = process[0]
        assert body['token'] not in str(command)
        assert kwargs['env']['ILBENCH_REMOTE_TOKEN'] == body['token']
        assert 'remote.server.host=127.0.0.1' in command
        assert not api.post(URL + '/stop', json={'role': 'server'}).json()['running']
        assert proc.returncode == -15
