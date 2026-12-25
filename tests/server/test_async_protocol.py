"""序列推理仅使用模拟模型和合成关节反馈。"""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ilbench import policy_server
from ilbench.config import load


def client_for(monkeypatch, model):
    config = load(['inference.checkpoint=fake.pt'])
    monkeypatch.setattr(policy_server, 'require', lambda *_: None)
    monkeypatch.setattr(policy_server, 'load_plugin', lambda _: SimpleNamespace(runtime=lambda _: model))
    return TestClient(policy_server.create_app(config, 'test'))


OBS = {'state': [0.] * 7, 'images': {}}
HEADERS = {'Authorization': 'Bearer test', 'X-Ilbench-Session': 'demo'}


def test_chunk_requests_are_authenticated_and_replanned(monkeypatch):
    events = []

    class Model:
        def reset(self):
            events.append('reset')

        def predict_chunk(self, inputs, size):
            events.append(size)
            return np.array([[0.1] * 7, [0.2] * 7])

    client = client_for(monkeypatch, Model())
    payload = {'observations': OBS, 'chunk_size': 5}
    assert client.post('/predict', json=payload).status_code == 401
    client.headers.update(HEADERS)
    for bad in (None, '2', False, 1, 51, 2.5):
        assert client.post('/predict', json={**payload, 'chunk_size': bad}).status_code == 422
    for step, status in [(0, 200), (2, 409), (1, 200), (1, 409)]:
        response = client.post('/predict', headers={'X-Ilbench-Step': str(step)}, json=payload)
        assert response.status_code == status
        if status == 200:
            assert response.json() == {'step': step, 'actions': [[0.1] * 7, [0.2] * 7]}
    assert events == ['reset', 5, 'reset', 5]


@pytest.mark.parametrize('out', [None, np.zeros((1, 7)), np.ones((2, 8)), np.full((2, 7), np.inf)])
def test_chunk_refuses_unsupported_and_malformed_models(monkeypatch, out):
    model = SimpleNamespace()
    if out is not None:
        model.predict_chunk = lambda *_: out
    client = client_for(monkeypatch, model)
    response = client.post('/predict', headers=HEADERS, json={'observations': OBS, 'chunk_size': 2})
    assert response.status_code == (501 if out is None else 500)
    assert 'actions' not in response.json()


def test_native_chunk_uses_one_forward_and_postprocesses_each_step(monkeypatch):
    import sys
    import torch

    from ilbench.policies import native

    calls = []

    class FakeModel:
        def to(self, device):
            return self

        def eval(self):
            return self

        def predict_action_chunk(self, batch):
            calls.append(batch)
            return torch.arange(21).reshape(1, 3, 7)

    def post(row):
        assert row.shape == (1, 7)
        return row + 1

    cfg = SimpleNamespace(type='smolvla', input_features={})
    factory = SimpleNamespace(
        get_policy_class=lambda _: SimpleNamespace(from_pretrained=lambda *a, **k: FakeModel()),
        make_pre_post_processors=lambda *a, **k: (lambda batch: batch, post),
    )
    monkeypatch.setitem(sys.modules, 'lerobot.configs.policies', SimpleNamespace(
        PreTrainedConfig=SimpleNamespace(from_pretrained=lambda _: cfg)))
    monkeypatch.setitem(sys.modules, 'lerobot.policies.factory', factory)
    monkeypatch.setattr(native, 'require', lambda *_: None)
    runtime = native.Native().runtime(load(['policy=smolvla', 'inference.checkpoint=fake']))
    actions = runtime.predict_chunk({'task': 'example'}, 2)
    np.testing.assert_array_equal(actions, np.arange(1, 15).reshape(2, 7))
    assert calls == [{'task': 'example'}]
