import json

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_data
from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / 'outputs' / 'train'
    monkeypatch.setattr(routes_data, 'resolve', lambda policy: ({'logging': {'train_root': str(root)}}, []))
    store = JobStore(tmp_path / 'jobs')
    client = TestClient(create_app(JobService(store=store)), base_url='http://127.0.0.1')
    return client, root, store


def job(store, name, created, action='train'):
    output = store.folder(name) / 'output'
    output.mkdir(parents=True)
    store.write({
        'id': name, 'action': action, 'status': 'completed', 'policy': 'bc',
        'created': created, 'output': str(output),
    })
    return output


def test_missing_outputs_and_unreadable_manifest_keep_old_jobs(workspace):
    client, root, store = workspace
    assert client.get('/api/training-runs').json() == []
    job(store, 'old', 1)
    (job(store, 'new', 2) / 'training-output.json').write_text('{')
    job(store, 'other', 3, 'record')
    rows = client.get('/api/training-runs').json()
    assert [row['id'] for row in rows] == ['new', 'old']
    assert all(row['folder'] is None for row in rows)
    assert not root.exists()


def test_jobs_and_folder_runs_merge_without_weight_loading(workspace):
    client, root, store = workspace
    bc = root / 'pick and place'
    step = bc / 'checkpoints/001000'
    step.mkdir(parents=True)
    (step / 'bc.pt').write_bytes(b'not a model')
    output = job(store, 'studio', 1)
    (output / 'training-output.json').write_text(json.dumps({'path': str(bc)}))
    native = root / 'groot_n15_20261221_120000_abcdef123456'
    (native / 'checkpoints/000500/pretrained_model').mkdir(parents=True)
    (native / 'metrics.jsonl').write_text('{"step":500,"loss":0.02}\ninvalid\n')
    (root / 'unrelated').mkdir()
    rows = client.get('/api/training-runs').json()
    assert rows == [
        {'id': 'folder:' + native.name, 'job_id': None, 'folder': native.name,
         'policy': 'groot_n15', 'status': 'folder'},
        {'id': 'studio', 'job_id': 'studio', 'folder': bc.name, 'policy': 'bc', 'status': 'completed'},
    ]
    url = '/api/training-runs/metrics'
    assert client.get(url, params={'folder': native.name}).json() == {'metrics': [{'step': 500, 'loss': 0.02}]}
    store.delete('studio')
    assert {row['id'] for row in client.get('/api/training-runs').json()} == {
        'folder:' + native.name, 'folder:' + bc.name,
    }
    assert client.get(url, params={'folder': bc.name}).json() == {'metrics': []}


def test_training_folders_ignore_links_and_reject_path_input(workspace, tmp_path):
    client, root, _ = workspace
    outside = tmp_path / 'elsewhere'
    for model in [outside, root / '.hidden', root / 'safe']:
        (model / 'checkpoints').mkdir(parents=True)
    (outside / 'metrics.jsonl').write_text('{"loss": 9}')
    (root / 'link').symlink_to(outside)
    (root / 'unsafe').mkdir()
    (root / 'unsafe/checkpoints').symlink_to(outside / 'checkpoints')
    (root / 'safe/metrics.jsonl').symlink_to(outside / 'metrics.jsonl')
    assert [row['folder'] for row in client.get('/api/training-runs').json()] == ['safe']
    url = '/api/training-runs/metrics'
    for name in ('link', 'unsafe', '.hidden', 'missing', str(outside), '../../elsewhere', 'safe/../safe'):
        assert client.get(url, params={'folder': name}).status_code == 404
    assert client.get(url, params={'folder': 'safe'}).json() == {'metrics': []}
    root.rename(root.with_name('real'))
    root.symlink_to(root.with_name('real'))
    assert client.get('/api/training-runs').json() == []
    assert client.get(url, params={'folder': 'safe'}).status_code == 404


def test_native_job_keeps_only_numeric_log_points_after_deletion(tmp_path):
    from ilbench.policies.training_output import MANIFEST
    from ilbench.paths import resolve_path

    root = tmp_path / 'outputs/train'
    model = root / 'act_sample'

    class Completed:
        def start(self, current, folder, on_exit):
            (model / 'checkpoints/001000/pretrained_model').mkdir(parents=True)
            output = resolve_path(current['output'])
            output.mkdir()
            (output / MANIFEST).write_text(json.dumps({'path': str(model)}))
            (folder / 'console.log').write_text(
                'unrelated log text\nstep:1K smpl:8K ep:10 epch:1.25 loss:0.032 grdn:0.2\n'
            )
            on_exit(current, 0)

        def is_active(self, ident):
            return False

    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Completed())
    run = service.launch('train', 'act', {'logging.train_root': str(root)})
    assert run['status'] == 'completed'
    service.delete([run['id']])
    assert not service.store.folder(run['id']).exists()
    assert json.loads((model / 'metrics.jsonl').read_text()) == {'loss': 0.032, 'source': 'log'}


def test_native_retention_never_overwrites_or_follows_external_manifest(workspace, tmp_path):
    from ilbench.server.services.training_runs import retain_native_metrics

    _, root, store = workspace
    output = job(store, 'isolated', 1)
    model = root / 'existing'
    model.mkdir(parents=True)
    (model / 'metrics.jsonl').write_text('{"loss":0.0001}\n')
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    (root / 'link').symlink_to(outside)
    log = tmp_path / 'console.log'
    log.write_text('step 123: eval_loss=0.1\n')
    for path in [model, outside, root / 'link']:
        (output / 'training-output.json').write_text(json.dumps({'path': str(path)}))
        retain_native_metrics(root, store.read('isolated'), log)
    assert not (outside / 'metrics.jsonl').exists()
    assert json.loads((model / 'metrics.jsonl').read_text()) == {'loss': 0.0001}
