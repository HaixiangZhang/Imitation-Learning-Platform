import signal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from ilbench.server.api import routes_cameras, routes_jobs
from ilbench.server.jobs.logs import LogReader, log_snapshot
from ilbench.server.jobs.runner import Runner


@pytest.mark.parametrize('operation', ['bind', 'unbind'])
@pytest.mark.parametrize('job', [{'action': 'record'}, {'action': 'remote'},
                                 {'action': 'inference', 'local_mode': 'preview'}])
def test_busy_camera_binding_refused_before_write(monkeypatch, operation, job):
    service = Mock()
    service.list.return_value = [job]
    write = Mock()
    monkeypatch.setattr(routes_cameras.camera_service, operation, write)
    stream = Mock()
    with pytest.raises(HTTPException) as error:
        getattr(routes_cameras, operation)(None, jobs=service, stream=stream)
    assert error.value.status_code == 409
    write.assert_not_called()
    stream.reload_cameras.assert_not_called()


@pytest.mark.parametrize('action', ['record', 'remote'])
def test_terminal_cannot_bypass_device_lock(monkeypatch, action):
    terminal = Mock()
    monkeypatch.setattr(routes_jobs, 'open_terminal', terminal)
    with pytest.raises(ValueError, match='作业入口'):
        routes_jobs.terminal(SimpleNamespace(action=action))
    terminal.assert_not_called()


def test_log_resume_preserves_partial_character_and_rotation(tmp_path):
    log = tmp_path / 'log'
    log.write_bytes('abc中'.encode()[:-1])
    text, offset = log_snapshot(log)
    assert (text, offset) == ('abc', 3)
    reader = LogReader(log, offset)
    try:
        assert reader.read() == ''
        with log.open('ab') as file:
            file.write('中'.encode()[-1:])
        assert reader.read() == '中'
        for index in range(100):
            log.replace(tmp_path / 'previous')
            log.write_text(f'new snapshot {index}')
            assert reader.read() == f'new snapshot {index}'
            assert reader.read() == ''
    finally:
        reader.close()


def test_runner_reaps_surviving_group_before_releasing_slot(monkeypatch):
    runner = Runner()
    parent = Mock(pid=112, returncode=0)
    parent.poll.return_value = parent.wait.return_value = 0
    runner._active['demo'] = parent
    signals = []

    def send(pid, sig):
        assert pid == parent.pid
        if signal.SIGKILL in signals:
            raise ProcessLookupError()
        if sig:
            signals.append(sig)

    def finished(job, code):
        assert code == 0 and runner.is_active(job['id'])
        assert signals == [signal.SIGTERM, signal.SIGKILL]

    monkeypatch.setattr('ilbench.server.jobs.runner.os.killpg', send)
    monkeypatch.setattr('ilbench.server.jobs.runner.TERMINATE_TIMEOUT', 0)
    runner._wait({'id': 'demo'}, parent, finished)
    assert not runner.is_active('demo')


def test_cpu_diagnostics_and_plugin_lookup_without_torch(monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv('CUDA_VISIBLE_DEVICES', '')
    subprocess.run([sys.executable, '-c', '''
import sys
from ilbench.config import load
from ilbench.policies.registry import load_plugin
from ilbench.server.runtime_info import runtime_info
from ilbench.server.services.train_advisor import hardware
assert not runtime_info()['gpu']['available']
assert hardware()[0] == 'cpu'
assert load_plugin(load([]))
assert 'torch' not in sys.modules and 'lerobot' not in sys.modules
'''], check=True)
