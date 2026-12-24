import json

import pytest

from ilbench.config import load
from ilbench.models import require
from ilbench.policies.training_output import model_directory

torch = pytest.importorskip('torch')
from ilbench.policies.bc import trainer
from ilbench.policies.bc.model import BC


DIMS = (1, 1, ['observation.images.front'])
PARTS = {'train': [0], 'val': [1], 'test': [2]}


class Episodes:
    hf_dataset = {'episode_index': [0, 1, 2]}

    def __getitem__(self, index):
        return {
            'observation.state': torch.tensor([float(index)]),
            'action': torch.tensor([float(index)]),
            'observation.images.front': torch.zeros(3, 16, 16),
        }


def test_parallel_uses_planned_primary_without_cuda(monkeypatch):
    calls = []
    model = BC(*DIMS)
    wrapper = object()

    def parallel(module, device_ids, output_device):
        calls.append((module, device_ids, output_device))
        return wrapper

    monkeypatch.setattr(torch.nn, 'DataParallel', parallel)
    assert trainer._parallel(model, []) is model
    assert trainer._parallel(model, [3, 1]) is wrapper
    assert calls == [(model, [3, 1], 3)]


@pytest.mark.parametrize('weight', [0.25, 1.0])
def test_action_loss_and_student_gradient(weight):
    student = torch.tensor([[2.0]], requires_grad=True)
    teacher = torch.tensor([[6.0]], requires_grad=True)
    batch = {'action': torch.tensor([[1.0]])}

    def predict_teacher(_):
        assert not torch.is_grad_enabled()
        return teacher.clone()

    loss = trainer._squared_error(lambda _: student, batch, predict_teacher, weight).mean()
    assert loss.item() == pytest.approx(1 - weight + 16 * weight)
    loss.backward()
    assert student.grad.item() == pytest.approx(2 * (1 - weight) - 8 * weight)
    assert teacher.grad is None


@pytest.mark.parametrize(('change', 'error'), [
    ({'dims': (2, 1, DIMS[2])}, '蒸馏教师'),
    ({'dims': (1, 2, DIMS[2])}, '蒸馏教师'),
    ({'dims': (1, 1, ['observation.images.wrist'])}, '蒸馏教师'),
    ({'split': {'train': [1], 'val': [0], 'test': [2]}}, '蒸馏教师'),
    ({'split': None}, 'invalid split'),
    ({'split': {'train': [False], 'val': [1], 'test': [2]}}, 'invalid split'),
    ({'weights': {'other': torch.zeros(1)}}, '模型结构'),
])
def test_incompatible_teacher(tmp_path, change, error):
    path = tmp_path / 'bc.pt'
    torch.save({'dims': DIMS, 'split': PARTS, 'weights': BC(*DIMS).state_dict(), **change}, path)
    with pytest.raises(ValueError, match=error):
        trainer._teacher(path, DIMS, PARTS)


def test_distill_then_resume_preserves_plain_weights_and_true_validation(tmp_path, monkeypatch):
    path = tmp_path / 'bc.pt'
    torch.save({'dims': DIMS, 'split': PARTS, 'weights': BC(*DIMS).state_dict()}, path)
    before = path.read_bytes()
    manifest = tmp_path / 'split.json'
    manifest.write_text(json.dumps(PARTS))
    c = load(['policy=bc', 'train.device=cpu', 'train.steps=1', 'train.distill_weight=1.0',
              f'train.distill_teacher={path}', f'dataset.split_file={manifest}',
              f'logging.output={tmp_path}', f'logging.train_root={tmp_path}/train'])
    require(c, "train")
    ds = Episodes()
    monkeypatch.setattr(trainer, 'dataset', lambda _: ds)
    # CPU 模拟并行包装；保存包装层会引入额外的 state_dict 键前缀。
    wrappers = []

    def wrap(model, devices):
        wrappers.append(model)
        return torch.nn.Sequential(model)

    monkeypatch.setattr(trainer, '_parallel', wrap)
    threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        for step in (1, 2):
            c.train['steps'] = step
            trainer.train(c)
            student, teacher = wrappers[-2:]
            assert not teacher.training
            assert all(not p.requires_grad and p.grad is None for p in teacher.parameters())
            assert path.read_bytes() == before
            checkpoint = model_directory(tmp_path) / f'checkpoints/{step:06d}/bc.pt'
            state = torch.load(checkpoint, map_location='cpu', weights_only=True)
            assert set(state) == {'dims', 'split', 'weights', 'step', 'optimizer'}
            assert state['step'] == step
            assert all(s['step'].item() == step for s in state['optimizer']['state'].values())
            restored = BC(*DIMS)
            restored.load_state_dict(state['weights'])
            val = {key: value.unsqueeze(0) for key, value in ds[1].items()}
            with torch.no_grad():
                expected = (restored(val) - val['action']).square().mean().item()
                torch.testing.assert_close(restored(val), student(val))
            metrics = json.loads((model_directory(tmp_path) / 'metrics.jsonl').read_text())
            assert metrics['val_mse'] == pytest.approx(expected)
            c.train['resume'] = str(checkpoint)
    finally:
        torch.set_num_threads(threads)
