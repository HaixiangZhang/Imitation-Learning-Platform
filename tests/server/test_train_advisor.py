import json

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.services import train_advisor as advisor


def test_recommend_uses_free_memory_model_and_images(monkeypatch, tmp_path):
    meta = tmp_path / 'meta'
    meta.mkdir()
    info = {'total_frames': 500, 'features': {'observation.images.USB Camera':
            {'dtype': 'video', 'shape': [480, 640, 3]}}}
    (meta / 'info.json').write_text(json.dumps(info))
    (tmp_path / 'config.json').write_text('{"optimizer_lr": 0.00007}')
    monkeypatch.setattr(advisor, 'hardware', lambda: ('cuda', 'test GPU', 8000, 12000))
    monkeypatch.setattr(advisor.models, 'inspect_pretrained',
                        lambda *args: {'status': 'ok', 'size_bytes': 500 * advisor.MIB})
    client = TestClient(create_app(), base_url='http://127.0.0.1')
    body = {'policy': 'smolvla', 'pretrained': str(tmp_path), 'root': str(tmp_path)}
    response = client.post('/api/models/recommend', json=body)
    assert response.status_code == 200, response.text
    values = response.json()['values']
    assert values['train.lr'] == 0.00007 and values['train.batch_size'] == 4
    assert values['train.steps'] == 1000 and values['train.checkpoint_every'] == 100
    info['features']['second'] = info['features']['observation.images.USB Camera']
    (meta / 'info.json').write_text(json.dumps(info))
    assert client.post('/api/models/recommend', json=body).json()['values']['train.batch_size'] == 2
    monkeypatch.setattr(advisor, 'hardware', lambda: ('cuda', 'busy GPU', 1000, 12000))
    low = client.post('/api/models/recommend', json=body).json()
    assert low['warnings'] and low['values']['train.batch_size'] == 1
    assert client.post('/api/models/recommend', json={'policy': '../bc'}).status_code == 400


def test_cpu_missing_metadata_and_strategy(monkeypatch):
    monkeypatch.setattr(advisor, 'hardware', lambda: ('cpu', 'CPU', 8192, 16384))
    bc = advisor.recommend('bc', None, None)
    act = advisor.recommend('act', None, None)
    assert bc['values']['train.device'] == 'cpu' and bc['warnings']
    assert bc['values']['train.lr'] != act['values']['train.lr']
    assert bc['values']['train.batch_size'] <= 2
