import json
import logging

import pytest

from ilbench.server.jobs.store import JobStore


def _job(ident='abc123', **extra):
    job = {
        'id': ident,
        'action': 'train',
        'policy': 'bc',
        'status': 'running',
        'created': 1.0,
        'command': ['python', '-m', 'ilbench.train'],
        'output': f'var/jobs/{ident}/output',
    }
    job.update(extra)
    return job


def test_store_roundtrip(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    job = _job()
    store.write(job)
    assert store.read('abc123') == job
    assert store.all()[0]['id'] == 'abc123'


def test_invalid_job_ids(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    for value in ('', '.', '..', '../x', 'a/b'):
        try:
            store.folder(value)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid id: {value!r}')


def test_all_skips_corrupt_records(tmp_path, caplog):
    store = JobStore(tmp_path / 'jobs')
    store.write(_job('good001', created=2.0))
    broken = store.folder('broken')
    broken.mkdir(parents=True)
    (broken / 'job.json').write_text('{"id": "broken",')

    with caplog.at_level(logging.WARNING, logger='ilbench.server.store'):
        jobs = store.all()

    assert [job['id'] for job in jobs] == ['good001']
    assert 'broken' in caplog.text


def test_all_sorts_by_creation_time(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    store.write(_job('older', created=1.0))
    store.write(_job('newer', created=5.0))
    assert [job['id'] for job in store.all()] == ['newer', 'older']


def test_read_missing_record_reports_not_found(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    with pytest.raises(FileNotFoundError):
        store.read('missing')


def test_read_corrupt_record_raises_runtime_error(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    folder = store.folder('broken')
    folder.mkdir(parents=True)
    (folder / 'job.json').write_text('not json')

    with pytest.raises(RuntimeError, match='not valid JSON'):
        store.read('broken')


def test_read_record_with_missing_fields_raises_runtime_error(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    folder = store.folder('partial')
    folder.mkdir(parents=True)
    (folder / 'job.json').write_text(json.dumps({'id': 'partial', 'status': 'running'}))

    with pytest.raises(RuntimeError, match='missing fields'):
        store.read('partial')

