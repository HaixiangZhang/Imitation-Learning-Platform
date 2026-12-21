import json
from pathlib import Path

import pytest

from ilbench.config import load
from ilbench.data.dataset import split
from ilbench.policies.training_output import model_directory

torch = pytest.importorskip('torch')
from ilbench.policies.bc import runtime, trainer


class Episodes:
    hf_dataset = {'episode_index': [0, 1, 2]}
    corrupt = None

    def __getitem__(self, index):
        return {
            'observation.state': torch.tensor([index / 3]),
            'action': torch.tensor([float('nan') if index == self.corrupt else index / 3]),
            'observation.images.front': torch.zeros(3, 16, 16),
        }


@pytest.fixture
def setup(tmp_path, monkeypatch):
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'train': [0], 'val': [1], 'test': [2]}))
    c = load(['policy=bc', 'train.device=cpu', 'train.steps=1', 'train.checkpoint_every=1',
              f'dataset.split_file={manifest}', f'logging.output={tmp_path}', f'logging.train_root={tmp_path}/outputs/train'])
    ds = Episodes()
    monkeypatch.setattr(trainer, 'dataset', lambda c: ds)
    return c, ds


@pytest.mark.parametrize('value', [
    None, [], {}, {'train': [0], 'val': [1]}, {'train': [0], 'val': [], 'test': [1, 2]},
    *({'train': ids, 'val': [1], 'test': [2]} for ids in ([False], [0.0], [0, 0], [0, 2], [3], '0')),
])
def test_bad_split_manifest(setup, value):
    c, ds = setup
    Path(c.dataset.split_file).write_text(json.dumps(value))
    with pytest.raises(ValueError, match='invalid split manifest'):
        split(ds, c)


@pytest.mark.parametrize('value', [False, 0.5, -1, '0'])
def test_bad_episode_id(setup, value):
    c, ds = setup
    ds.hf_dataset = {'episode_index': [value, 1, 2]}
    with pytest.raises(ValueError, match='episode_index'):
        split(ds, c)


@pytest.fixture
def one_step(setup, tmp_path):
    c, ds = setup
    threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        trainer.train(c)
        checkpoint = model_directory(tmp_path) / 'checkpoints/000001/bc.pt'
        c.train.update(steps=2, resume=str(checkpoint))
        yield c, ds, checkpoint
    finally:
        torch.set_num_threads(threads)


def test_cpu_resume_saves_once_per_step(one_step, tmp_path):
    c, ds, checkpoint = one_step
    trainer.train(c)
    metrics = (tmp_path / 'metrics.jsonl').read_text().splitlines()
    assert [json.loads(row)['step'] for row in metrics] == [1, 2]
    assert (checkpoint.parents[2] / 'metrics.jsonl').read_text().splitlines() == metrics[:1]
    assert (model_directory(tmp_path) / 'metrics.jsonl').read_text().splitlines() == metrics[1:]
    assert torch.load(checkpoint, weights_only=True)['step'] == 1
    checkpoint = model_directory(tmp_path) / 'checkpoints/000002/bc.pt'
    state = torch.load(checkpoint, weights_only=True)
    assert state['step'] == 2
    assert all(item['step'].item() == 2 for item in state['optimizer']['state'].values())
    c.inference.update(checkpoint=str(checkpoint), device='cpu')
    assert runtime.load_runtime(c)(ds[2]).shape == (1,)


@pytest.mark.parametrize('index', [0, 1])
def test_corrupt_sample_preserves_checkpoint(one_step, index):
    c, ds, checkpoint = one_step
    before = checkpoint.read_bytes()
    ds.corrupt = index
    with pytest.raises(ValueError, match='非有限'):
        trainer.train(c)
    assert checkpoint.read_bytes() == before


def test_interrupted_save_preserves_checkpoint(one_step, tmp_path, monkeypatch):
    c, ds, checkpoint = one_step
    before = checkpoint.read_bytes()

    def fail(state, path):
        Path(path).write_bytes(b'incomplete')
        raise OSError('disk full')

    monkeypatch.setattr(torch, 'save', fail)
    with pytest.raises(OSError, match='disk full'):
        trainer.train(c)
    assert checkpoint.read_bytes() == before
    assert len((tmp_path / 'metrics.jsonl').read_text().splitlines()) == 1


@pytest.mark.parametrize(('change', 'error'), [
    ({'step': True}, '步数'), ({'step': 2}, '步数'), ({'optimizer': None}, '优化器'),
    ({'dims': (1, 1, ['other'])}, 'mismatch'),
    ({'split': {'train': [1], 'val': [0], 'test': [2]}}, 'mismatch'),
    ({'split': {'train': [False], 'val': [1], 'test': [2]}}, 'invalid split'),
])
def test_bad_resume_does_not_touch_new_output(one_step, change, error, tmp_path):
    c, ds, checkpoint = one_step
    state = torch.load(checkpoint, weights_only=True)
    torch.save({**state, **change}, checkpoint)
    c.logging['output'] = str(tmp_path / 'new')
    with pytest.raises(ValueError, match=error):
        trainer.train(c)
    assert not (tmp_path / 'new').exists()


def test_nonfinite_model_is_rejected_before_inference(one_step):
    c, ds, checkpoint = one_step
    state = torch.load(checkpoint, weights_only=True)
    next(iter(state['weights'].values())).fill_(float('nan'))
    torch.save(state, checkpoint)
    c.inference.update(checkpoint=str(checkpoint), device='cpu')
    with pytest.raises(ValueError, match='非有限'):
        runtime.load_runtime(c)


def test_nonfinite_optimizer_cannot_resume(one_step):
    c, ds, checkpoint = one_step
    state = torch.load(checkpoint, weights_only=True)
    next(iter(state['optimizer']['state'].values()))['exp_avg'].fill_(float('inf'))
    torch.save(state, checkpoint)
    with pytest.raises(ValueError, match='优化器状态包含非有限值'):
        trainer.train(c)
