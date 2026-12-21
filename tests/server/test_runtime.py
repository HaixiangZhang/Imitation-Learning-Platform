import builtins
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from conftest import camera_name
from ilbench.config import wrap
from ilbench.paths import PROJECT_ROOT
from ilbench.server import runtime_info as runtime_module
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.runtime_info import _cuda_info, runtime_info
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'


@pytest.fixture(autouse=True)
def stable_probe(monkeypatch, tmp_path):
    monkeypatch.setattr("ilbench.paths.VAR_DIR", tmp_path)
    # 不加载 torch，也不依赖宿主机 GPU。
    monkeypatch.setattr(
        runtime_module,
        '_cuda_info',
        lambda: {'available': False, 'devices': [], 'cuda': None, 'error': ''},
    )


def client_for(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url=BASE_URL)


def _config(**extra):
    base = {'camera': {'devices': {}}, 'hub': {'offline': True}}
    base.update(extra)
    return wrap(base)


def test_runtime_endpoint_reports_interpreter_and_packages(tmp_path):
    data = client_for(tmp_path).get('/api/runtime').json()

    assert data['python']['executable'] == sys.executable
    assert data['python']['version']
    assert data['project_root'] == str(PROJECT_ROOT)
    assert data['offline'] is True
    assert set(data['packages']) == {'fastapi', 'torch', 'lerobot'}
    assert data['packages']['fastapi']
    assert data['gpu'] == {'available': False, 'devices': [], 'cuda': None, 'error': ''}
    assert isinstance(data['serial_ports'], list)
    assert [camera['name'] for camera in data['cameras']] == [camera_name()]


def test_missing_packages_are_reported_as_null(monkeypatch):
    monkeypatch.setattr(runtime_module, '_version', lambda name: None)
    data = runtime_info(_config())
    assert data['packages'] == {'fastapi': None, 'torch': None, 'lerobot': None}


def test_camera_probe_only_checks_node_existence(tmp_path):
    present = tmp_path / 'video0'
    present.write_bytes(b'')
    missing = tmp_path / 'video9'
    config = _config(
        camera={
            'devices': {
                'top': {
                    'type': 'opencv',
                    'index_or_path': str(present),
                    'width': 640,
                    'height': 480,
                    'fps': 30,
                },
                'wrist': {
                    'type': 'opencv',
                    'index_or_path': str(missing),
                    'width': 320,
                    'height': 240,
                    'fps': 30,
                },
            }
        }
    )

    cameras = {camera['name']: camera for camera in runtime_info(config=config)['cameras']}
    assert cameras['top']['exists'] is True
    assert cameras['wrist']['exists'] is False
    assert cameras['top']['width'] == 640
    assert cameras['top']['fps'] == 30.0


def test_serial_ports_merge_scanned_and_configured_nodes(tmp_path, monkeypatch):
    dev = tmp_path / 'dev'
    dev.mkdir()
    (dev / 'com-7-tty').write_text('')
    monkeypatch.setattr(runtime_module, 'SERIAL_DIR', dev)
    config = _config(
        robot={'args': {'port': str(dev / 'com-7-tty')}},
        teleoperator={'args': {'port': str(dev / 'com-9-tty')}},
    )

    ports = {port['path']: port for port in runtime_info(config=config)['serial_ports']}
    assert ports[str(dev / 'com-7-tty')]['exists'] is True
    assert ports[str(dev / 'com-7-tty')]['configured'] is True
    assert ports[str(dev / 'com-9-tty')]['exists'] is False
    assert ports[str(dev / 'com-9-tty')]['configured'] is True


def test_cuda_probe_degrades_when_torch_is_missing(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == 'torch':
            raise ImportError('torch is not installed')
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', fake_import)
    _cuda_info.cache_clear()
    try:
        info = _cuda_info()
    finally:
        _cuda_info.cache_clear()
    assert info['available'] is False
    assert 'torch unavailable' in info['error']


def test_importing_runtime_module_does_not_load_heavy_dependencies():
    code = (
        'import sys, ilbench.server.runtime_info; '
        'print("torch" in sys.modules, "lerobot" in sys.modules)'
    )
    env = {**os.environ, 'PYTHONPATH': str(PROJECT_ROOT / 'src')}
    result = subprocess.run(
        [sys.executable, '-c', code],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == 'False False'


def test_snapshot_reuse_rescan_and_binding(tmp_path, monkeypatch):
    from ilbench.server.services import runtime_cache
    env = {'kind': 'conda', 'prefix': 'first'}
    monkeypatch.setattr(runtime_cache, '_environment', lambda: env)
    scans = []

    def check():
        scans.append(1)
        return {'ok': True, 'lines': ['offline']}

    monkeypatch.setattr(runtime_cache, '_checks', check)
    client = client_for(tmp_path)
    first = client.get('/api/runtime').json()
    assert first['checks']['ok'] and first['binding']['matches']
    assert client.get('/api/runtime').json() == first
    assert len(scans) == 1
    assert (tmp_path / 'runtime.json').stat().st_mode & 0o077 == 0
    env = {'kind': 'venv', 'prefix': 'second'}
    assert not client.post('/api/runtime/scan').json()['binding']['matches']
    assert len(scans) == 2
    assert client.post('/api/runtime/bind').json()['binding']['prefix'] == 'second'
    env = None
    assert client.post('/api/runtime/bind').status_code == 400
    (tmp_path / 'runtime.json').write_text('{')
    assert client.get('/api/runtime').json()['binding'] is None
