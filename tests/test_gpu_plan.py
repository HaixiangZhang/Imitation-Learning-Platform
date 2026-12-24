import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.policies import native
from ilbench.policies.gpu_plan import plan_gpus, visible_devices


def _config():
    c = load(['policy=act', 'train.device=cuda', 'train.batch_size=12'])
    c.train['gpu_count'] = 2
    return c


def _sharded():
    return load(['policy=smolvla', 'train.device=cuda', 'train.gpu_count=2',
                 'train.model_sharding=true', 'train.batch_size=1'])


def _fake_cuda(monkeypatch, memory):
    def info(index):
        if memory[index] is None:
            raise RuntimeError('busy')
        return memory[index], 100

    cuda = SimpleNamespace(is_available=lambda: bool(memory), device_count=lambda: len(memory), mem_get_info=info)
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=cuda))


def test_auto_selection_uses_visible_memory_and_stable_ties(monkeypatch):
    _fake_cuda(monkeypatch, [10, 50, 50, None, 80, 0])
    c = _config()
    assert plan_gpus(c) == [4, 1]
    c.train['gpu_count'] = 6
    with pytest.raises(RuntimeError, match='仅有 4 张'):
        plan_gpus(c)
    _fake_cuda(monkeypatch, [])
    with pytest.raises(RuntimeError, match='CUDA'):
        plan_gpus(c)


def test_default_does_not_require_cuda(monkeypatch):
    c = load(['policy=act'])
    monkeypatch.setitem(sys.modules, 'torch', None)
    assert plan_gpus(c) == []
    c.train.pop('gpu_count', None)
    assert plan_gpus(c) == []


@pytest.mark.parametrize('field,value', [
    ('gpu_count', True), ('gpu_count', 2.0), ('gpu_count', 0),
    ('device', 'cpu'), ('device', 'cuda:1'), ('batch_size', 3), ('batch_size', 0),
])
def test_invalid_plans_rejected_before_device_access(field, value, monkeypatch):
    c = _config()
    c.train[field] = value
    monkeypatch.setitem(sys.modules, 'torch', None)
    with pytest.raises(ValueError):
        plan_gpus(c)


def test_visible_devices_keeps_parent_mask():
    assert visible_devices([2, 0], {}) == '2,0'
    assert visible_devices([2, 0], {'CUDA_VISIBLE_DEVICES': '3,5,4'}) == '4,3'
    for mask in ['', '3', '3,3']:
        with pytest.raises(RuntimeError, match='CUDA_VISIBLE_DEVICES'):
            visible_devices([1, 0], {'CUDA_VISIBLE_DEVICES': mask})


@pytest.mark.parametrize('sharded', [False, True])
def test_native_launch_isolated_single_node(tmp_path, monkeypatch, sharded):
    c = _sharded() if sharded else _config()
    _fake_cuda(monkeypatch, [40, 10, 90])
    monkeypatch.setattr(native, 'require', lambda *_: None)
    monkeypatch.setattr(native, 'snapshot', lambda _: tmp_path)
    monkeypatch.setattr(native, 'dataset', lambda _: object())
    monkeypatch.setattr(native, 'split', lambda *_: {'train': [0]})
    monkeypatch.setattr(native, 'camera_keys', lambda _: ['observation.images.front'])
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    monkeypatch.setattr(native, 'new_model_directory', lambda *_: tmp_path / 'run')
    parent = {'CUDA_VISIBLE_DEVICES': 'GPU-a,GPU-b,GPU-c', 'HF_HUB_OFFLINE': '1',
              'ACCELERATE_USE_CPU': 'true', 'ACCELERATE_TORCH_DEVICE': 'cuda:0', 'PYTHONPATH': 'elsewhere'}
    inherited = {'WORLD_SIZE': '4', 'LOCAL_RANK': '2', 'RANK': '3', 'MASTER_PORT': '5000',
                 'OMPI_COMM_WORLD_SIZE': '4', 'PMI_SIZE': '4', 'ACCELERATE_USE_FSDP': 'true'}
    if sharded:
        parent.update(inherited)
    monkeypatch.setattr(native.hub, 'env', lambda _: dict(parent))
    launches = []
    monkeypatch.setattr(native.subprocess, 'run', lambda args, **kw: launches.append((args, kw)))
    native.Native().train(c)
    ((args, options),) = launches
    assert options['check']
    env = options['env']
    assert env['CUDA_VISIBLE_DEVICES'] == 'GPU-c,GPU-a'
    assert env['HF_HUB_OFFLINE'] == '1' and env['ACCELERATE_USE_CPU'] == 'false'
    assert 'ACCELERATE_TORCH_DEVICE' not in env
    if sharded:
        assert args[:3] == [sys.executable, '-m', 'ilbench.policies.smolvla_sharded']
        assert not any(a.startswith(('--multi_gpu', '--num_processes', '--resume', '--config_path')) for a in args)
        assert [a for a in args if a.startswith('--batch_size=')] == ['--batch_size=1']
        assert '--policy.input_features=null' in args
        assert inherited.keys().isdisjoint(env)
        assert env['PYTHONPATH'].split(os.pathsep) == [str(Path(native.__file__).resolve().parents[2]), 'elsewhere']
    else:
        assert args[:4] == [sys.executable, '-m', 'accelerate.commands.launch', '--multi_gpu']
        assert '--num_processes=2' in args and '--num_machines=1' in args and '--gpu_ids=all' in args
        assert args[args.index('--module') + 1] == 'lerobot.scripts.lerobot_train'
        assert '--batch_size=6' in args
    assert '--policy.device=cuda' in args
    assert '--policy.push_to_hub=false' in args and f'--output_dir={tmp_path / "run"}' in args


def test_resume_changes_world_size_without_replacing_optimizer(tmp_path, monkeypatch):
    c = _config()
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    path = tmp_path / 'pretrained_model/train_config.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'dataset': {'root': c.dataset.root, 'episodes': [0]}, 'batch_size': 3,
                                'job': {'target': 'remote'}, 'save_checkpoint_to_hub': True}))
    state = tmp_path / 'training_state/training_step.json'
    state.parent.mkdir()
    state.write_text(json.dumps({'step': 7, 'num_processes': 4, 'batch_size': 3}))
    c.train['resume'] = str(path)
    for count in (2, 1):
        c.train['gpu_count'] = count
        args = native.train_args(c, tmp_path, {'train': [0]}, [])
        assert '--resume=true' in args and f'--config_path={path}' in args
        assert '--job.target=local' in args and '--save_checkpoint_to_hub=false' in args
        assert f'--batch_size={12 // count}' in args
        assert not any(a.startswith('--policy.optimizer_lr=') for a in args)
    c.train['steps'] = 7
    with pytest.raises(ValueError, match='train.steps'):
        native.train_args(c, tmp_path, {'train': [0]}, [])
    c.train['steps'] = 8
    c.train.extra['batch_size'] = 3
    with pytest.raises(ValueError, match='duplicate override'):
        native.train_args(c, tmp_path, {'train': [0]}, [])


def test_no_silent_fallback_to_custom_single_process_command(tmp_path):
    c = _config()
    c.backend['train_command'] = 'custom-train'
    with pytest.raises(ValueError, match='lerobot-train'):
        native.train_args(c, tmp_path, {'train': [0]}, [])


@pytest.mark.parametrize('memory', [[], [80], [10, None]])
def test_sharding_does_not_fallback_when_gpus_are_missing(memory, monkeypatch):
    _fake_cuda(monkeypatch, memory)
    with pytest.raises(RuntimeError, match='CUDA|仅有 1 张'):
        plan_gpus(_sharded())


@pytest.mark.parametrize('change', [
    {'gpu_count': 1}, {'gpu_count': 3}, {'device': 'cpu'}, {'batch_size': 0},
    {'resume': 'training.json'}, {'extra': {'policy.device': 'cpu'}},
])
def test_sharding_rechecks_mutated_config_before_gpu_or_command(change, tmp_path, monkeypatch):
    c = _sharded()
    c.train.update(change)
    monkeypatch.setitem(sys.modules, 'torch', None)
    with pytest.raises(ValueError):
        plan_gpus(c)
    with pytest.raises(ValueError):
        native.train_args(c, tmp_path, {'train': [0]}, [])
