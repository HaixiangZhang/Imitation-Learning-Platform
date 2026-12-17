import json
import os

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


class FakeRunner:
    def __init__(self):
        self.active: set[str] = set()

    def start(self, job, folder, on_exit):
        self.active.add(job['id'])

    def stop(self, ident):
        if ident not in self.active:
            raise KeyError(ident)
        self.active.discard(ident)

    def is_active(self, ident):
        return ident in self.active


def build(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    runner = FakeRunner()
    service = JobService(store=store, runner=runner)
    return TestClient(create_app(service), base_url='http://127.0.0.1'), service, runner


def write_job(service, ident, status='completed', created=1.0, valid=True):
    if not valid:
        folder = service.store.folder(ident)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'job.json').write_text('{"id": "broken",')
        return
    service.store.write({
        'id': ident,
        'action': 'inference',
        'policy': 'bc',
        'status': status,
        'created': created,
        'command': ['python', '-m', 'ilbench.inference'],
        'output': str(service.store.folder(ident) / 'output'),
    })


def test_delete_removes_job_folder(tmp_path):
    client, service, _ = build(tmp_path)
    write_job(service, 'job001')
    write_job(service, 'job002')
    write_job(service, 'job003')

    response = client.post('/api/jobs/delete', json={'ids': ['job001', 'job002']})

    assert response.status_code == 200
    assert response.json() == {'ok': True, 'deleted': ['job001', 'job002'], 'skipped': []}
    assert not service.store.folder('job001').exists()
    assert not service.store.folder('job002').exists()
    assert [job['id'] for job in service.store.all()] == ['job003']


def test_delete_skips_running_job(tmp_path):
    client, service, runner = build(tmp_path)
    write_job(service, 'run001', status='running')
    runner.active.add('run001')

    response = client.post('/api/jobs/delete', json={'ids': ['run001']})

    assert response.status_code == 200
    assert response.json() == {
        'ok': True,
        'deleted': [],
        'skipped': [{'id': 'run001', 'reason': 'running'}],
    }
    assert service.store.folder('run001').is_dir()


def test_delete_removes_interrupted_job_and_keeps_runner_clean(tmp_path):
    client, service, runner = build(tmp_path)
    write_job(service, 'stale01', status='running')

    response = client.post('/api/jobs/delete', json={'ids': ['stale01']})

    assert response.json()['deleted'] == ['stale01']
    assert runner.is_active('stale01') is False
    assert not service.store.folder('stale01').exists()


def test_delete_skips_missing_job(tmp_path):
    client, _, _ = build(tmp_path)

    response = client.post('/api/jobs/delete', json={'ids': ['nope123']})

    assert response.json() == {
        'ok': True,
        'deleted': [],
        'skipped': [{'id': 'nope123', 'reason': 'missing'}],
    }


def test_delete_removes_corrupt_record(tmp_path):
    client, service, _ = build(tmp_path)
    write_job(service, 'broken1', valid=False)

    response = client.post('/api/jobs/delete', json={'ids': ['broken1']})

    assert response.json()['deleted'] == ['broken1']


def test_delete_empty_ids_returns_400(tmp_path):
    client, _, _ = build(tmp_path)

    assert client.post('/api/jobs/delete', json={'ids': []}).status_code == 400


def test_delete_invalid_id_returns_400(tmp_path):
    client, service, _ = build(tmp_path)
    write_job(service, 'job001')

    response = client.post('/api/jobs/delete', json={'ids': ['job001', '../escape']})

    assert response.status_code == 400
    assert service.store.folder('job001').is_dir()


def test_delete_rejects_folder_outside_jobs_root(tmp_path):
    client, service, _ = build(tmp_path)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'job.json').write_text(json.dumps({
        'id': 'escape',
        'action': 'inference',
        'status': 'completed',
        'created': 1.0,
        'output': str(outside / 'output'),
    }))
    os.symlink(outside, service.store.root / 'escape')

    response = client.post('/api/jobs/delete', json={'ids': ['escape']})

    assert response.status_code == 400
    assert 'outside' in response.json()['error']
    assert (outside / 'job.json').is_file()
