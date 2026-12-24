import json
import sys
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from ilbench.config import load
from ilbench.policies.gpu_plan import plan_gpus
from ilbench.server.app import create_app
from ilbench.server.services import train_advisor as advisor
from ilbench.server.services.config_service import resolve


def gpu_fixture(monkeypatch, *memory):
    def info(index):
        if memory[index] is None:
            raise RuntimeError('busy')
        return memory[index] * advisor.MIB, 16384 * advisor.MIB

    cuda = SimpleNamespace(is_available=lambda: True, device_count=lambda: len(memory),
                           mem_get_info=info, get_device_name=lambda i: f'GPU {i}')
    monkeypatch.setattr(advisor, 'cuda_possible', lambda: True)
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=cuda))


def test_recommend_uses_free_memory_model_and_images(monkeypatch, tmp_path):
    meta = tmp_path / 'meta'
    meta.mkdir()
    info = {'total_frames': 500, 'features': {'observation.images.USB Camera':
            {'dtype': 'video', 'shape': [480, 640, 3]}}}
    (meta / 'info.json').write_text(json.dumps(info))
    (tmp_path / 'config.json').write_text('{"optimizer_lr": 0.00007}')
    gpu_fixture(monkeypatch, 8000)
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
    gpu_fixture(monkeypatch, 1000)
    low = client.post('/api/models/recommend', json=body).json()
    assert low['warnings'] and low['mode'] == 'unavailable' and not low['values']
    assert client.post('/api/models/recommend', json={'policy': '../bc'}).status_code == 400


def test_cpu_missing_metadata_and_strategy(monkeypatch):
    monkeypatch.setattr(advisor, 'hardware', lambda: ('cpu', 'CPU', 8192, 16384, []))
    bc = advisor.recommend('bc', None, None)
    act = advisor.recommend('act', None, None)
    assert bc['values']['train.device'] == 'cpu' and bc['warnings']
    assert bc['values']['train.lr'] != act['values']['train.lr']
    assert bc['values']['train.batch_size'] <= 2


def test_parallel_uses_weakest_selected_card_and_recomputes_steps(monkeypatch, tmp_path):
    gpu_fixture(monkeypatch, 2000, 10000, None, 12000)
    (tmp_path / 'meta').mkdir()
    (tmp_path / 'meta/info.json').write_text('{"total_frames": 1600}')
    result = advisor.recommend('act', None, str(tmp_path), 0.8)
    assert result['mode'] == 'parallel'
    assert [g['index'] for g in result['gpus']] == [3, 1, 0]
    values = result['values']
    assert values['train.batch_size'] == 32 and values['train.gpu_count'] == 2
    assert values['train.steps'] == 1200 and values['train.checkpoint_every'] == 120
    assert 'train.model_sharding' not in values
    _, args = resolve('act', values)
    config = load(args)
    assert config.train.lr == 0.00001
    assert plan_gpus(config) == result['selected_gpus'] == [3, 1]

    gpu_fixture(monkeypatch, 12000, 6000)
    single = advisor.recommend('act', None, None)
    assert single['mode'] == 'single' and single['selected_gpus'] == [0]
    assert single['values']['train.batch_size'] == 16


def test_sharding_automatic_and_requested(monkeypatch, tmp_path):
    monkeypatch.setattr(advisor.models, 'inspect_pretrained',
                        lambda *args: {'status': 'ok', 'size_bytes': 2000 * advisor.MIB})
    monkeypatch.setattr(advisor.metadata, 'version', lambda _: '0.6.0')
    gpu_fixture(monkeypatch, 7800, 7900)
    client = TestClient(create_app(), base_url='http://127.0.0.1')
    body = dict(policy='smolvla', pretrained=str(tmp_path))
    def post(**extra):
        return client.post('/api/models/recommend', json={**body, **extra})

    result = post().json()
    assert result['mode'] == 'sharded'
    values = result['values']
    assert values['train.model_sharding'] is True and values['train.batch_size'] == 1
    _, args = resolve('smolvla', values)
    config = load(args)
    assert plan_gpus(config) == result['selected_gpus'] == [1, 0]
    assert post(allow_sharding=False).json()['mode'] == 'unavailable'
    assert post(sharding='true').status_code == 422
    gpu_fixture(monkeypatch, 16000, 16000)
    assert post().json()['mode'] == 'parallel'
    assert post(sharding=True).json()['mode'] == 'sharded'
    assert post(sharding=True, pretrained=None).json()['values'] == {}
    assert post(sharding=True, policy='bc').json()['values'] == {}
    monkeypatch.setattr(advisor.metadata, 'version', lambda _: '0.5.0')
    assert post(sharding=True).json()['mode'] == 'unavailable'


@pytest.mark.parametrize('memory', [(16000,), (16000, 2000), (None, 0)])
def test_insufficient_shards_never_applied(monkeypatch, memory):
    gpu_fixture(monkeypatch, *memory)
    monkeypatch.setattr(advisor.models, 'inspect_pretrained',
                        lambda *args: {'status': 'ok', 'size_bytes': 2000 * advisor.MIB})
    monkeypatch.setattr(advisor.metadata, 'version', lambda _: '0.6.0')
    result = advisor.recommend('smolvla', 'model', None, sharding=True)
    assert result['mode'] == 'unavailable' and result['warnings']
    assert not result['values'] and not result['selected_gpus']
