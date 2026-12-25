from io import BytesIO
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
        proc = SimpleNamespace(returncode=None, pid=12345, stderr=None)
        proc.poll = lambda: proc.returncode
        proc.terminate = lambda: setattr(proc, 'returncode', -15)
        proc.wait = lambda timeout: proc.returncode
        calls.append((command, kwargs, proc))
        return proc

    monkeypatch.setattr(connection_service, '_owns_listener', lambda pid, port: False)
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


def test_host_forward_preserves_configured_remote_port(process, monkeypatch):
    server = SimpleNamespace(port=9245)
    monkeypatch.setattr(connection_service, 'load', lambda _: SimpleNamespace(remote=SimpleNamespace(server=server)))
    with client() as api:
        body = dict(role='host', target='alice@gpu:2222', local_port=9321)
        started = api.post(URL + '/start', json=body).json()
        assert started['running'] and started['url'] == 'http://127.0.0.1:9321/predict'
        assert api.get(URL).json()['url'] == started['url']
        command, kwargs, _ = process[0]
        assert command[-5:] == ['-p', '2222', '-L', '127.0.0.1:9321:127.0.0.1:9245', 'alice@gpu']
        assert 'StrictHostKeyChecking=yes' in command and 'BatchMode=yes' in command
        assert not kwargs.get('shell')
        assert not api.post(URL + '/stop', json={'role': 'host'}).json()['running']
        default = api.post(URL + '/start', json={'role': 'host', 'target': 'gpu-alias'}).json()
        assert default['url'] == 'http://127.0.0.1:9245/predict'
        assert '-p' not in process[1][0]
        assert process[1][0][-2:] == ['127.0.0.1:9245:127.0.0.1:9245', 'gpu-alias']


def test_invalid_connection_ports_do_not_start_any_process(process):
    with client() as api:
        for value in [True, 1.5, '9010', -1, 0, 65536]:
            response = api.post(URL + '/start', json=dict(role='host', target='gpu', local_port=value))
            assert response.status_code == 422
        for target in ['gpu:0', 'gpu:65536', 'alice@gpu:1234:9876', 'gpu:2222 -N']:
            assert api.post(URL + '/start', json=dict(role='host', target=target)).status_code == 400
        server = dict(role='server', policy='bc', checkpoint='local.pt', device='cpu', token='fake')
        assert api.post(URL + '/start', json={**server, 'local_port': 9321}).status_code == 422
        assert not process


def test_policy_server_accepts_resume_file_as_inference_directory(process, tmp_path):
    folder = tmp_path / 'pretrained_model'
    folder.mkdir()
    resume = folder / 'train_config.json'
    resume.write_text('{}')
    body = dict(role='server', token='fake', checkpoint=str(resume), policy='smolvla', device='cuda')
    with client() as api:
        missing = api.post(URL + '/start', json=body)
        assert missing.status_code == 400 and 'config.json' in missing.json()['error']
        assert not process
        (folder / 'config.json').write_text('{}')
        assert api.post(URL + '/start', json=body).json()['running']
        assert f'inference.checkpoint="{folder}"' in process[0][0]


def test_ready_waits_for_listener_and_server_response(process, monkeypatch, tmp_path):
    with client() as api:
        body = dict(role='host', target='user@gpu', local_port=9123)
        assert api.post(URL + '/start', json=body).json()['ready'] is False
        assert api.get(URL).json()['ready'] is False
        monkeypatch.setattr(connection_service, '_owns_listener', lambda pid, port: port == 9123)
        assert api.get(URL).json()['ready'] is True
        process[0][2].returncode = 255
        failed = api.get(URL).json()
        assert failed['error'] and not failed['ready'] and not failed['running']
        path = tmp_path / 'bc.pt'
        path.touch()
        body = dict(role='server', token='private-value', checkpoint=str(path), policy='bc', device='cpu')
        assert not api.post(URL + '/start', json=body).json()['ready']
        monkeypatch.setattr(connection_service, '_owns_listener', lambda *_: True)
        monkeypatch.setattr(connection_service, '_responding', lambda _: False)
        assert not api.get(URL).json()['ready']
        monkeypatch.setattr(connection_service, '_responding', lambda _: True)
        assert api.get(URL).json()['ready']
        monkeypatch.setattr(connection_service, '_owns_listener', lambda *_: None)
        assert api.get(URL).json()['ready'] is None
        assert not api.post(URL + '/stop', json={'role': 'server'}).json()['ready']


def test_readiness_checks_listener_owner_and_challenge():
    import os
    import sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/health' and 'Authorization' not in self.headers
            self.send_response(401)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()

    with HTTPServer(('127.0.0.1', 0), Handler) as http:
        port = http.server_port
        if sys.platform == 'linux':
            assert connection_service._owns_listener(os.getpid(), port)
            assert connection_service._owns_listener(os.getppid(), port) is not True
        http.timeout = 2
        worker = Thread(target=http.handle_request)
        worker.start()
        assert connection_service._responding(port)
        worker.join(timeout=3)
    assert not connection_service._responding(port)


@pytest.mark.parametrize('message,expected', [
    ('kex_exchange_identification: Connection closed by remote host', '握手中断'),
    ('Permission denied (publickey).', '公钥授权'),
    ('Host key verification failed.', '指纹校验失败'),
    ('bind: Address already in use', '端口被占用'),
])
def test_ssh_exit_reports_failure_stage_without_raw_output(monkeypatch, message, expected):
    stream = BytesIO(f'private-name {message} private-path'.encode())
    proc = SimpleNamespace(returncode=255, stderr=stream, poll=lambda: 255)
    monkeypatch.setattr(connection_service.subprocess, 'Popen', lambda *args, **kwargs: proc)
    with client() as api:
        data = api.post(URL + '/start', json=dict(role='host', target='user@gpu')).json()
        assert not data['running'] and not data['ready']
        assert expected in data['error'] and '255' in data['error']
        assert 'private' not in data['error'] and stream.closed
