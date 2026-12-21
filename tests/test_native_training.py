import json

import pytest

from ilbench.config import load
from ilbench.policies import native


def test_native_dataset_features_and_lr(monkeypatch, tmp_path):
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    c = load(['policy=smolvla', 'train.lr=0.00003'])
    args = native.train_args(c, tmp_path, {'train': [2, 0]}, ['observation.images.USB Camera'])
    assert '--dataset.video_backend=pyav' in args
    assert '--policy.input_features=null' in args
    assert '--policy.optimizer_lr=3e-05' in args
    assert '--dataset.episodes=[2, 0]' in args
    assert not any('video8' in arg for arg in args)


def test_native_resume_keeps_saved_optimizer_and_rejects_different_data(monkeypatch, tmp_path):
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    path = tmp_path / 'train_config.json'
    c = load(['policy=smolvla', f'train.resume={path}'])
    key = 'observation.images.USB Camera'
    path.write_text(json.dumps({'dataset': {'root': c.dataset.root, 'episodes': [1, 3]},
                                'policy': {'input_features': {key: {'type': 'VISUAL'}}}}))
    args = native.train_args(c, tmp_path, {'train': [1, 3]}, [key])
    assert '--resume=true' in args and f'--config_path={path}' in args
    assert not any(a.startswith(('--policy.path=', '--batch_size=', '--policy.optimizer_lr=')) for a in args)
    with pytest.raises(ValueError, match='划分'):
        native.train_args(c, tmp_path, {'train': [1, 4]}, [key])
    with pytest.raises(ValueError, match='相机'):
        native.train_args(c, tmp_path, {'train': [1, 3]}, ['other'])
    c.dataset['root'] = 'other'
    with pytest.raises(ValueError, match='路径'):
        native.train_args(c, tmp_path, {'train': [1, 3]}, [key])


def test_selected_ratio_and_fixed_split_reach_native_training(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ilbench.data.dataset import split

    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    dataset = SimpleNamespace(hf_dataset={'episode_index': list(range(20))})
    config = load(['policy=act', 'dataset.train_fraction=0.65', 'dataset.val_fraction=0.2'])
    parts = split(dataset, config)
    assert [len(parts[k]) for k in ('train', 'val', 'test')] == [13, 4, 3]
    assert '--dataset.episodes=' + json.dumps(parts['train']) in native.train_args(config, tmp_path, parts, [])
    file = tmp_path / 'split.json'
    file.write_text(json.dumps(parts))
    assert split(dataset, load([f'dataset.split_file={file}'])) == parts
    for value in ['0', '0.9', 'true', 'null']:
        with pytest.raises(ValueError, match='比例'):
            load(['dataset.train_fraction=' + value])


def test_native_training_receives_fresh_model_directory(tmp_path, monkeypatch):
    from ilbench.policies.training_output import model_directory

    log_dir = tmp_path / 'job'
    root = tmp_path / 'outputs/train'
    c = load(['policy=act', f'logging.output={log_dir}', f'logging.train_root={root}'])
    monkeypatch.setattr(native, 'require', lambda *_: None)
    monkeypatch.setattr(native, 'dataset', lambda _: object())
    monkeypatch.setattr(native, 'split', lambda *_: {'train': [0]})
    monkeypatch.setattr(native, 'camera_keys', lambda _: ['observation.images.front'])
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    monkeypatch.setattr(native.hub, 'env', lambda _: {})
    outputs = []

    def fake_train(args, **kwargs):
        path = model_directory(log_dir)
        assert path.parent == root and path.name.startswith('act_')
        assert not path.exists() and f'--output_dir={path}' in args
        (path / 'checkpoints/000001/pretrained_model').mkdir(parents=True)
        outputs.append(path)

    monkeypatch.setattr(native.subprocess, 'run', fake_train)
    for _ in range(2):
        native.Native().train(c)
    assert len(set(outputs)) == 2
    assert (log_dir / 'split.json').is_file()
