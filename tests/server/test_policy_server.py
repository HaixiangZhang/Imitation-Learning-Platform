import base64
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from PIL import Image

from ilbench import policy_server
from ilbench.config import load
from ilbench.policies.bc import trainer
from ilbench.paths import PROJECT_ROOT
from ilbench.train import checkpoint
from ilbench.policies.remote_client import RemoteClient


def observation():
    buffer = io.BytesIO()
    Image.new('RGB', (32, 32), color='red').save(buffer, format='JPEG')
    return {'state': [0.] * 7, 'images': {'observation.images.live': base64.b64encode(buffer.getvalue()).decode()}}


def test_service_auth_validation_and_session_reset(tmp_path, monkeypatch):
    events = []

    class Model:
        camera_keys = ('observation.images.train',)

        def reset(self):
            events.append('reset')

        def __call__(self, batch):
            image = batch[self.camera_keys[0]]
            assert image.shape == (3, 32, 32) and image[0, 0, 0] > .9
            events.append('predict')
            return np.zeros(7)

    config = load([f'inference.checkpoint={tmp_path}/fake.pt'])
    (tmp_path / 'fake.pt').touch()
    monkeypatch.setattr(policy_server, 'load_plugin', lambda c: SimpleNamespace(runtime=lambda c: Model()))
    with pytest.raises(ValueError, match='TOKEN'):
        policy_server.create_app(config, '')
    client = TestClient(policy_server.create_app(config, 'test'))
    assert client.get('/health').status_code == 401
    assert client.post('/predict', json={}).status_code == 401
    client.headers.update({'Authorization': 'Bearer test', 'X-Ilbench-Session': 'one'})
    assert client.get('/health').json()['device'] == 'cpu'
    for changes in [{'state': [True] * 7}, {'state': [1e60] * 7}, {'state': [0]}, {'images': {}},
                    {'images': {'observation.images.live': 'badjpeg'}}]:
        assert client.post('/predict', json={'observations': {**observation(), **changes}}).status_code == 422
    assert not events
    for session, step, status in [('one', 0, 200), ('one', 1, 200), ('two', 0, 200), ('one', 2, 409)]:
        response = client.post('/predict', json={'observations': observation()},
                               headers={'X-Ilbench-Session': session, 'X-Ilbench-Step': str(step)})
        assert response.status_code == status
    assert events == ['reset', 'predict', 'predict', 'reset', 'predict']
    config.remote.server['max_request_bytes'] = 5
    assert client.post('/predict', json={'observations': observation()}).status_code == 413


def test_trained_bc_over_loopback(tmp_path, monkeypatch):
    """用真实 BC 训练、独立服务进程、HTTP 客户端验证协议，全程使用合成样本。"""
    class Synthetic:
        hf_dataset = {'episode_index': list(range(10))}

        def __getitem__(self, index):
            return {'observation.state': torch.zeros(7), 'action': torch.full((7,), .02),
                    'observation.images.train': torch.zeros(3, 32, 32)}

    monkeypatch.setattr(trainer, 'dataset', lambda _: Synthetic())
    config = load(['train.device=cpu', 'train.steps=1', 'train.batch_size=2',
                   'dataset.train_fraction=0.6', 'dataset.val_fraction=0.2', f'logging.output={tmp_path}',
                   f'logging.train_root={tmp_path}/train'])
    trainer.train(config)
    weights = checkpoint(tmp_path)
    assert weights.relative_to(tmp_path / 'train').parts[1:] == ('checkpoints', '000001', 'bc.pt')
    assert [len(v) for v in json.loads((tmp_path / 'split.json').read_text()).values()] == [6, 2, 2]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(16)
    process = subprocess.Popen(
        [sys.executable, str(PROJECT_ROOT / 'scripts/serve_remote.py'), '--policy', 'bc',
         '--checkpoint', str(weights), '--device', 'cpu', '--port', str(port)],
        env={**os.environ, 'ILBENCH_REMOTE_TOKEN': token, 'OMP_NUM_THREADS': '1'},
    )
    try:
        url = f'http://127.0.0.1:{port}/predict'
        client = RemoteClient(url, token, timeout_s=3)
        deadline = time.monotonic() + 30
        while not client.ping()['ok']:
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(.1)
        assert RemoteClient(url, 'wrong').ping()['status'] == 401
        for _ in range(2):
            response = client.predict(observation())
            assert response['ok'] and len(response['action']) == 7 and np.isfinite(response['action']).all()
    finally:
        process.terminate()
        process.wait(timeout=10)
