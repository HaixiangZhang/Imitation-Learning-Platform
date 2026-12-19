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



def test_launch_persists_effective_config_and_data_versions(tmp_path, monkeypatch):
    import hashlib
    from unittest.mock import Mock

    from ilbench.config import load, snapshot
    from ilbench.data.quality import fingerprint
    from ilbench.server.jobs import metadata
    from ilbench.server.services.job_service import JobService

    root = tmp_path / 'dataset'
    (root / 'meta').mkdir(parents=True)
    info = root / 'meta' / 'info.json'
    info.write_text('{"episodes": 2}')
    monkeypatch.setattr(metadata, '_git_commit', lambda: 'a' * 40)
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Mock())
    job = service.launch('train', 'bc', {'dataset.root': str(root), 'train.steps': 17})
    stored = service.store.read(job['id'])
    config = load(stored['command'][4:])
    assert config.train.steps == 17
    assert config.logging.output == job['output']
    assert stored['git_commit'] == 'a' * 40
    assert stored['config_hash'] == hashlib.sha256((snapshot(config) / 'config.yaml').read_bytes()).hexdigest()
    assert stored['dataset_fingerprint'] == fingerprint(root)
    info.write_text('{"episodes": 3}')
    assert stored['dataset_fingerprint'] != fingerprint(root)


def test_metadata_without_git_and_with_trials(tmp_path, monkeypatch):
    import hashlib

    from ilbench.server.jobs import metadata

    monkeypatch.setattr(metadata, 'PROJECT_ROOT', tmp_path)
    path = tmp_path / 'trials.json'
    path.write_text('[{"success": true}]')
    data = metadata.launch_metadata('evaluate', [str(path)])
    assert data['git_commit'] is None
    assert data['dataset_fingerprint'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert data['config_hash'] == metadata.launch_metadata('train', ['remote.token=placeholder'])['config_hash']
    assert data['config_hash'] != metadata.launch_metadata('train', ['train.steps=17'])['config_hash']


def test_record_keyboard_commands_are_scoped_to_active_keyboard_jobs(tmp_path):
    from unittest.mock import Mock

    from ilbench.server.services.job_service import JobService

    runner = Mock()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    for mode in ('leader', 'hybrid', 'keyboard'):
        job = service.launch('record', overrides={'teleop.mode': mode}, confirm=True)
        assert job['teleop_mode'] == mode
        if mode != 'keyboard':
            with pytest.raises(ValueError, match='仅键盘'):
                service.keyboard_step(job['id'], 0, 1)
    ident = job['id']
    for joint, direction in [(7, 1), (0, 0), (True, -1)]:
        with pytest.raises(ValueError):
            service.keyboard_step(ident, joint, direction)
    with pytest.raises(ValueError, match='禁止手动控制'):
        service.keyboard_step(ident, 2, -1)
    (service.store.folder(ident) / 'control_state.json').write_text('{"phase":"active","token":"active"}')
    service.keyboard_step(ident, 2, -1)
    command = json.loads((service.store.folder(ident) / 'gripper.txt').read_text())
    assert command['joint'] == 2 and command['direction'] == -1 and command['time'] > 0
    runner.is_active.return_value = False
    with pytest.raises(ValueError, match='已结束'):
        service.keyboard_step(ident, 2, 1)
