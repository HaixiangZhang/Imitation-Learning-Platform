import pytest
from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService
from ilbench.train import best_val, read_metrics


@pytest.mark.parametrize('status', ['completed', 'running'])
def test_job_training_curve_uses_valid_rows_only(tmp_path, status, monkeypatch):
    store = JobStore(tmp_path / 'jobs')
    output = store.folder('job001') / 'output'
    output.mkdir(parents=True)
    store.write({
        'id': 'job001', 'action': 'train', 'policy': 'bc', 'status': status,
        'created': 1.0, 'command': [], 'output': str(output),
    })
    service = JobService(store=store)
    monkeypatch.setattr(service.runner, "is_active", lambda ident: True)
    client = TestClient(create_app(service), base_url='http://127.0.0.1')
    url = '/api/jobs/job001'
    assert client.get(url).json()['metrics'] == []
    (output / 'metrics.jsonl').write_bytes(
        b'{"step":1000,"val_mse":0.12}\n'
        b'null\n[]\n42\nfalse\ninvalid\n'
        b'{"step":2000,"val_mse":NaN}\n'
        b'{"step":3000,"loss":Infinity}\n'
        b'{"step":4000,"loss":1e999}\n'
        b'{"step":5000,"other":[-Infinity]}\n'
        b'{"step":6000,"val_mse":0.0}\n'
        b'{"step":7000,"val_mse":'
    )
    expected = [{'step': 1000, 'val_mse': 0.12}, {'step': 6000, 'val_mse': 0.0}]
    assert client.get(url).json()['metrics'] == expected
    assert read_metrics(output) == expected
    assert best_val(expected) == (0.0, 6000)


def test_missing_metrics_are_not_inferred_from_weights_or_logs(tmp_path):
    (tmp_path / 'checkpoints' / '001000').mkdir(parents=True)
    (tmp_path / 'console.log').write_text('step:1K loss:0.012')
    assert read_metrics(tmp_path) == []


def test_native_training_log_fallback_is_bounded_and_secondary(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    folder = store.folder('job001')
    output = folder / 'output'
    output.mkdir(parents=True)
    job = {
        'id': 'job001', 'action': 'train', 'policy': 'act', 'status': 'completed',
        'created': 1.0, 'output': str(output),
    }
    store.write(job)
    service = JobService(store=store)
    (folder / 'console.log').write_text(
        'step 200: eval_loss=0.1312\n' + 'x' * 70000 + '\n'
        'INFO step:1K smpl:8K ep:10 epch:1.25 loss:0.032 grdn:0.2 lr:1.0e-4\n'
        'INFO step:1K smpl:9K ep:11 epch:1.50 loss:0.021 grdn:0.2 lr:1.0e-4\n'
        'INFO step 1250: eval_loss=0.0123\n'
        'step:2K loss:0.001\n'
        'step:2K smpl:8K ep:10 epch:1.25 loss:0.01abc\n'
        'step:2K smpl:8K ep:10 epch:1.25 loss:NaN\n'
        'step 1600: eval_loss=1e999\n'
    )
    assert service.detail('job001')['metrics'] == [
        {'loss': 0.032, 'source': 'log'},
        {'loss': 0.021, 'source': 'log'},
        {'step': 1250, 'eval_loss': 0.0123, 'source': 'log'},
    ]
    store.write({**job, 'action': 'evaluate'})
    assert service.detail('job001')['metrics'] == []
    store.write(job)
    (output / 'metrics.jsonl').write_text('{"step":100,"loss":0.02134}\n')
    assert service.detail('job001')['metrics'] == [{'step': 100, 'loss': 0.02134}]
