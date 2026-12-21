import json

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService


def build(tmp_path, ident='job001', action='train', status='completed'):
    store = JobStore(tmp_path / 'jobs')
    output = tmp_path / 'output'
    output.mkdir(parents=True, exist_ok=True)
    store.write({
        'id': ident,
        'action': action,
        'policy': 'bc',
        'status': status,
        'created': 1.0,
        'command': ['python', '-m', 'ilbench.train'],
        'output': str(output),
    })
    return TestClient(create_app(JobService(store=store)), base_url="http://127.0.0.1"), output


def test_result_missing_file_returns_unavailable(tmp_path):
    client, _ = build(tmp_path)

    response = client.get('/api/jobs/job001/result')

    assert response.status_code == 200
    assert response.json() == {'available': False, 'result': None, 'error': None}


def test_result_reads_output_result_json(tmp_path):
    client, output = build(tmp_path)
    payload = {
        'schema_version': 1,
        'action': 'train',
        'status': 'completed',
        'summary': {'steps': 1000, 'policy': 'bc'},
        'metrics': {'val_mse': 0.0123, 'loss': 0.04},
        'artifacts': ['var/jobs/job001/output/weights.pt'],
        'quality': {'passed': True, 'errors': [], 'warnings': ['fps 低于配置']},
        'dataset': {'episodes': 20, 'fingerprint': 'abc'},
        'config': {'train': {'steps': 1000}},
        'versions': {'python': '3.10.14', 'torch': '2.4.0'},
    }
    (output / 'result.json').write_text(json.dumps(payload, ensure_ascii=False))

    response = client.get('/api/jobs/job001/result')

    assert response.status_code == 200
    data = response.json()
    assert data['available'] is True
    assert data['error'] is None
    assert data['result'] == payload
    assert data['result']['quality']['warnings'] == ['fps 低于配置']


def test_result_invalid_json_does_not_500(tmp_path):
    client, output = build(tmp_path)
    (output / 'result.json').write_text('{"action": "train"')

    response = client.get('/api/jobs/job001/result')

    assert response.status_code == 200
    data = response.json()
    assert data['available'] is False
    assert data['error']


def test_result_non_object_json_is_unavailable(tmp_path):
    client, output = build(tmp_path)
    (output / 'result.json').write_text('[1, 2, 3]')

    response = client.get('/api/jobs/job001/result')

    assert response.status_code == 200
    assert response.json()['available'] is False


def test_result_missing_job_returns_404(tmp_path):
    client, _ = build(tmp_path)
    assert client.get('/api/jobs/missing/result').status_code == 404


def test_detail_still_exposes_log_and_artifacts(tmp_path):
    client, output = build(tmp_path)
    (output / 'metrics.jsonl').write_text('{"step": 1, "loss": 0.5}\n')

    detail = client.get('/api/detail', params={'id': 'job001'}).json()

    assert detail['job']['id'] == 'job001'
    assert detail['log_size'] == 0
    assert detail['metrics'] == [{'step': 1, 'loss': 0.5}]
    assert any(path.endswith('metrics.jsonl') for path in detail['artifacts'])


def test_training_summary_finds_model_not_optimizer(tmp_path):
    from ilbench.server.api.routes_data import _weight_items
    from ilbench.train import checkpoint

    client, output = build(tmp_path)
    root = tmp_path / 'outputs/train'
    model = root / 'act_example'
    step = model / 'checkpoints/010000'
    native = step / 'pretrained_model'
    native.mkdir(parents=True)
    (native / 'config.json').write_text('{}')
    (native / 'model.safetensors').touch()
    (step / 'training_state').mkdir()
    (step / 'training_state/optimizer_state.safetensors').touch()
    (step.parent / 'last').symlink_to(step)
    (output / 'training-output.json').write_text(json.dumps({'path': str(model)}))
    assert checkpoint(output) == native
    assert _weight_items(root) == [native]
    (output / 'result.json').write_text(json.dumps({
        'action': 'train', 'artifacts': [{'name': 'checkpoint', 'path': str(native)}],
    }))
    detail = client.get('/api/detail', params={'id': 'job001'}).json()
    assert str(native) in detail['artifacts']
