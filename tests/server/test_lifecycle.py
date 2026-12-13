import logging
import signal
import sys
import threading
import time

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'


def _service(tmp_path):
    return JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())


def _start(service, command, ident='job0001'):
    job = {
        'id': ident,
        'action': 'train',
        'policy': 'bc',
        'status': 'running',
        'created': time.time(),
        'command': command,
        'output': f'var/jobs/{ident}/output',
    }
    folder = service.store.folder(ident)
    folder.mkdir(parents=True)
    exited = threading.Event()
    service.runner.start(job, folder, lambda current, code: exited.set())
    return job, exited


def _wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_stop_sends_sigterm_and_logs_exit_code(tmp_path, caplog):
    service = _service(tmp_path)
    job, exited = _start(service, [sys.executable, '-c', 'import time; time.sleep(60)'])
    process = service.runner._active[job['id']]

    with caplog.at_level(logging.INFO, logger='ilbench.server.runner'):
        service.runner.stop(job['id'])

    assert exited.wait(5)
    assert process.returncode == -signal.SIGTERM
    assert 'exit code -15' in caplog.text


def test_stop_escalates_to_sigkill_after_timeout(tmp_path):
    service = _service(tmp_path)
    script = tmp_path / 'stubborn.py'
    marker = tmp_path / 'ready'
    script.write_text(
        'import signal, time\n'
        'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
        f'open({str(marker)!r}, "w").write("ready")\n'
        'time.sleep(60)\n'
    )
    job, exited = _start(service, [sys.executable, str(script)])
    process = service.runner._active[job['id']]
    assert _wait_for(marker.exists)

    service.runner.stop(job['id'], timeout=0.3)

    assert exited.wait(5)
    assert process.returncode == -signal.SIGKILL


def test_stop_unknown_job_raises_keyerror(tmp_path):
    service = _service(tmp_path)
    try:
        service.runner.stop('missing')
    except KeyError:
        return
    raise AssertionError('stop() accepted an unknown job id')


def test_lifespan_shutdown_stops_runner_and_stream(tmp_path, caplog):
    service = _service(tmp_path)
    job, exited = _start(service, [sys.executable, '-c', 'import time; time.sleep(60)'])
    process = service.runner._active[job['id']]

    class FakeStream:
        closed = False

        def close(self):
            self.closed = True

    stream = FakeStream()
    app = create_app(service)
    app.state.stream = stream

    with caplog.at_level(logging.INFO, logger='ilbench.server.runner'):
        with TestClient(app, base_url=BASE_URL) as client:
            assert client.get('/api/health').json() == {'ok': True}
            assert process.poll() is None

    assert exited.wait(5)
    assert process.returncode is not None
    assert not service.runner.is_active(job['id'])
    assert stream.closed is True
    assert app.state.stream is None
    assert 'stopped with exit code' in caplog.text


def test_lifespan_shutdown_without_stream(tmp_path):
    app = create_app(_service(tmp_path))
    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get('/api/health').status_code == 200
    assert getattr(app.state, 'stream', None) is None
