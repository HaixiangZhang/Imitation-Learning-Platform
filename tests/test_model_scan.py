"""模型和断点快检只读本地临时文件。"""

import json
from pathlib import Path

import pytest

from ilbench import models
from ilbench.config import load


def tensor(path: Path) -> bytes:
    header = b'{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'.ljust(64)
    data = len(header).to_bytes(8, 'little') + header + bytes(4)
    path.write_bytes(data)
    return data


def model(folder: Path):
    folder.mkdir(parents=True)
    (folder / 'config.json').write_text('{"type":"smolvla"}')
    tensor(folder / 'model.safetensors')


def test_structure_and_types(tmp_path):
    folder = tmp_path / 'models/smolvla_base'
    model(folder)
    assert models.scan('smolvla', root=tmp_path)['suggested'] == 'models/smolvla_base'
    assert not models.scan('pi05', root=tmp_path)['suggested']
    assert models.inspect_pretrained('pi05', folder, tmp_path)['status'] == 'incomplete'
    (folder / 'policy_preprocessor.json').write_text('{"steps":[{"state_file":"missing.safetensors"}]}')
    assert 'missing.safetensors' in models.inspect_pretrained('smolvla', folder, tmp_path)['detail']
    (folder / 'config.json').write_text('not json')
    assert 'config.json' in models.inspect_pretrained('smolvla', folder, tmp_path)['detail']


def test_weight_index_and_truncation(tmp_path):
    folder = tmp_path / 'models/vla'
    model(folder)
    shard = folder / 'part.safetensors'
    (folder / 'model.safetensors').rename(shard)
    index = folder / 'model.safetensors.index.json'
    for ref in ('../part.safetensors', 'absent.safetensors', '/tmp/bad'):
        index.write_text(json.dumps({'weight_map': {'w': ref}}))
        assert models.inspect_pretrained('smolvla', folder, tmp_path)['status'] == 'incomplete'
    index.write_text(json.dumps({'weight_map': {'other': shard.name}}))
    assert '张量' in models.inspect_pretrained('smolvla', folder, tmp_path)['detail']
    index.write_text(json.dumps({'weight_map': {'w': shard.name}}))
    assert models.inspect_pretrained('smolvla', folder, tmp_path)['size_bytes'] == shard.stat().st_size
    shard.write_bytes(shard.read_bytes()[:-1])
    assert '截断' in models.inspect_pretrained('smolvla', folder, tmp_path)['detail']


def test_no_link_escape(tmp_path):
    outside = tmp_path / 'outside'
    model(outside)
    (tmp_path / 'models').mkdir()
    link = tmp_path / 'models/foreign'
    link.symlink_to(outside, target_is_directory=True)
    assert models.inspect_pretrained('smolvla', link, tmp_path)['status'] == 'incomplete'
    (tmp_path / 'weights').symlink_to(outside, target_is_directory=True)
    (outside / 'bc.pt').write_bytes(b'x')
    assert not models.checkpoints('bc', tmp_path)['candidates']


def test_bc_checkpoint_structure_without_loading(tmp_path, monkeypatch):
    import torch

    path = tmp_path / 'var/outputs/run/bc.pt'
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(torch, 'load', lambda *args, **kwargs: pytest.fail('must not load weights'))
    torch.save({'weights': torch.ones(1), 'dims': (), 'optimizer': {}, 'step': 8, 'split': {}}, path)
    [item] = models.checkpoints('bc', tmp_path)['candidates']
    assert item['status'] == 'ok' and item['path'] == 'var/outputs/run/bc.pt'
    torch.save({'weights': torch.ones(1)}, path)
    assert models.inspect_resume('bc', path)['status'] == 'incomplete'


def test_native_resume_validates_training_state_and_policy(tmp_path):
    run = tmp_path / 'var/jobs/id/output/native/checkpoints/00010'
    folder, state = run / 'pretrained_model', run / 'training_state'
    model(folder)
    config = folder / 'train_config.json'
    config.write_text('{"policy":{"type":"smolvla"},"scheduler":{"type":"cosine"}}')
    state.mkdir()
    (state / 'training_step.json').write_text('{"step":10}')
    (state / 'optimizer_param_groups.json').write_text('[{"params":[1]}]')
    tensor(state / 'optimizer_state.safetensors')
    tensor(state / 'rng_state.safetensors')
    assert 'scheduler_state' in models.inspect_resume('smolvla', config)['detail']
    (state / 'scheduler_state.json').write_text('{"last_epoch":10}')
    (run.parent / 'last').symlink_to(run, target_is_directory=True)
    alias, item = models.checkpoints('smolvla', tmp_path)['candidates']
    assert alias['latest'] == 'last → 00010'
    assert alias['path'].endswith('/checkpoints/last/pretrained_model/train_config.json')
    assert models.inspect_resume('smolvla', alias['path'], tmp_path)['status'] == 'ok'
    assert item['status'] == 'ok' and item['path'] == config.relative_to(tmp_path).as_posix()
    assert models.inspect_resume('pi05', config)['status'] == 'incomplete'
    c = load(['policy=smolvla', 'policy.pretrained=models/missing', f'train.resume={config}'])
    models.require(c, 'train')
    (state / 'rng_state.safetensors').unlink()
    with pytest.raises(ValueError, match='rng_state'):
        models.require(c, 'train')


def test_smolvlm_external_cache_warning_is_separate_from_weights(tmp_path, monkeypatch):
    folder = tmp_path / 'models/smolvla_base'
    model(folder)
    (folder / 'config.json').write_text('{"type":"smolvla","vlm_model_name":"org/vision"}')
    monkeypatch.setenv('HF_HUB_CACHE', str(tmp_path / 'hub'))
    item = models.inspect_pretrained('smolvla', folder, tmp_path)
    assert item['status'] == 'ok' and 'org/vision' in item['warning']
    repo = tmp_path / 'hub/models--org--vision'
    (repo / 'refs').mkdir(parents=True)
    (repo / 'refs/main').write_text('abcd')
    snapshot = repo / 'snapshots/abcd'
    model(snapshot)
    for name in ['tokenizer.json', 'preprocessor_config.json']:
        (snapshot / name).write_text('{}')
    assert 'warning' not in models.inspect_pretrained('smolvla', folder, tmp_path)


def test_smolvlm_sibling_is_dependency_not_policy(tmp_path, monkeypatch):
    monkeypatch.setenv('HF_HUB_CACHE', str(tmp_path / 'empty'))
    base = tmp_path / 'models/smolvla_base'
    vision = tmp_path / 'models/vision'
    model(base)
    model(vision)
    (vision / 'config.json').write_text('{"model_type":"smolvlm"}')
    for name in ('tokenizer.json', 'preprocessor_config.json'):
        (vision / name).write_text('{}')

    def configure(vlm, tokenizer):
        (base / 'config.json').write_text(json.dumps({'type': 'smolvla', 'vlm_model_name': vlm}))
        (base / 'policy_preprocessor.json').write_text(json.dumps({'steps': [
            {'registry_name': 'tokenizer_processor', 'config': {'tokenizer_name': tokenizer}},
        ]}))
        [candidate] = models.scan('smolvla', root=tmp_path)['candidates']
        assert candidate['path'] == 'models/smolvla_base'
        return candidate.get('warning', '')

    assert '已发现 models/vision' in configure('org/vision', 'org/vision')
    assert 'tokenizer_name' in configure('models/vision', 'org/vision')
    assert not configure('models/vision', 'models/vision')


def test_checkpoint_priority_and_link_filter(tmp_path):
    import torch

    primary = tmp_path / 'outputs/train/bc_example/checkpoints/000002/bc.pt'
    old = tmp_path / 'var/jobs/legacy/output/bc.pt'
    for target in (primary, old):
        target.parent.mkdir(parents=True)
        torch.save({'weights': torch.ones(1), 'dims': (), 'optimizer': {}, 'step': 2, 'split': {}}, target)
    (primary.parent / 'link.pt').symlink_to(old)
    (primary.parent.parent / 'last').symlink_to(primary.parent, target_is_directory=True)
    (primary.parent.parent / '.tmp-save').mkdir()
    (primary.parent.parent / '.tmp-save/bc.pt').write_bytes(b'partial')
    result = models.checkpoints('bc', tmp_path)['candidates']
    assert result[0]['path'] == 'outputs/train/bc_example/checkpoints/last/bc.pt'
    assert [item['path'] for item in result[1:]] == [p.relative_to(tmp_path).as_posix() for p in (primary, old)]
    assert result[1]['name'] == 'bc_example · 000002'
    inference = models.checkpoints('bc', tmp_path, inference=True)['candidates']
    assert 'outputs/train/bc_example/checkpoints/last/bc.pt' in {item['path'] for item in inference}
    custom = tmp_path / 'newroot'
    primary.parents[3].rename(custom)
    candidates = models.checkpoints('bc', tmp_path, train_root='newroot')['candidates']
    # Moving the run invalidates the absolute link. Never return its stale path.
    assert candidates[0]['path'] == 'newroot/bc_example/checkpoints/000002/bc.pt'
    assert candidates[0]['latest'] == 'last 不可用 · 最新可用步数 000002'
    assert not any('/last/' in item['path'] for item in candidates)
    link = custom / 'bc_example/checkpoints/last'
    assert link.readlink() == primary.parent
    link.unlink()
    link.symlink_to('000002', target_is_directory=True)
    restored = models.checkpoints('bc', tmp_path, train_root='newroot')['candidates']
    assert restored[0]['path'] == 'newroot/bc_example/checkpoints/last/bc.pt'


@pytest.mark.parametrize('target', ['000010', 'absolute', 'missing', '../external', 'last', 'directory'])
def test_inference_last_is_local_and_does_not_require_optimizer(tmp_path, target):
    checkpoints = tmp_path / 'outputs/train/run/checkpoints'
    step = checkpoints / '000010'
    model(step / 'pretrained_model')
    last = checkpoints / 'last'
    if target == 'directory':
        model(last / 'pretrained_model')
    else:
        last.symlink_to(step if target == 'absolute' else target, target_is_directory=True)
    items = models.checkpoints('smolvla', tmp_path, inference=True)['candidates']
    paths = {item['path'] for item in items if item['status'] == 'ok'}
    assert items[0]['latest'].startswith('last')
    if target in ('missing', '../external', 'last'):
        assert '不可用' in items[0]['latest'] and '000010' in items[0]['path']
    else:
        assert '/last/' in items[0]['path']
    assert 'outputs/train/run/checkpoints/000010/pretrained_model' in paths
    assert ('outputs/train/run/checkpoints/last/pretrained_model' in paths) == (
        target in ('000010', 'absolute', 'directory')
    )
    assert not any(item['status'] == 'ok' for item in models.checkpoints('smolvla', tmp_path)['candidates'])


def test_latest_per_run_uses_highest_valid_number_not_modification_time(tmp_path):
    root = tmp_path / 'outputs/train'
    for run in ('a', 'b'):
        steps = root / run / 'checkpoints'
        model(steps / '10/pretrained_model')
        model(steps / '9/pretrained_model')
        (steps / '11/pretrained_model').mkdir(parents=True)
    (root / 'b/checkpoints/last').symlink_to('9')
    data = models.checkpoints('smolvla', tmp_path, inference=True)
    latest = {item['path']: item['latest'] for item in data['candidates'] if 'latest' in item}
    assert latest == {
        'outputs/train/a/checkpoints/10/pretrained_model': 'last 缺失 · 最新可用步数 10',
        'outputs/train/b/checkpoints/last/pretrained_model': 'last → 9',
    }
    assert not (root / 'a/checkpoints/last').exists()
    assert not data['unavailable_last']


def test_last_only_dangling_or_external_link_returns_diagnostic(tmp_path):
    steps = tmp_path / 'outputs/train/run/checkpoints'
    steps.mkdir(parents=True)
    model(tmp_path / 'external/pretrained_model')
    (steps / 'last').symlink_to(tmp_path / 'external')
    data = models.checkpoints('smolvla', tmp_path, inference=True)
    assert data['candidates'] == []
    assert data['unavailable_last'] == ['outputs/train/run/checkpoints/last']
