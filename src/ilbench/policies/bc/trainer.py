import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from torch.utils.data import DataLoader, Subset

from ...config import snapshot
from ...data.dataset import camera_keys, dataset, split, validate_split
from ..training_output import new_model_directory
from .model import BC
from .runtime import load_checkpoint


def _check_optimizer(optimizer):
    for state in optimizer.state.values():
        if any(torch.is_tensor(v) and not torch.isfinite(v).all() for v in state.values()):
            raise ValueError('BC 优化器状态包含非有限值')


def _resume(c, dims, parts, model, optimizer):
    checkpoint = load_checkpoint(c.train.resume, c.train.device)
    validate_split(checkpoint.get('split'), {i for values in parts.values() for i in values})
    if checkpoint['dims'] != dims or checkpoint['split'] != parts:
        raise ValueError('resume mismatch: 请核对状态和动作维度、相机及数据划分')
    step = checkpoint.get('step')
    if type(step) is not int or not 0 <= step < c.train.steps:
        raise ValueError('BC 续训要求有效的已完成步数，且 train.steps 必须大于该步数')
    if not isinstance(checkpoint.get('optimizer'), dict):
        raise ValueError('BC 续训缺少优化器状态')
    model.load_state_dict(checkpoint['weights'])
    try:
        optimizer.load_state_dict(checkpoint['optimizer'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('BC 续训优化器状态不匹配') from exc
    _check_optimizer(optimizer)
    return step


def _squared_error(model, batch):
    prediction = model(batch)
    if prediction.shape != batch['action'].shape:
        raise ValueError('BC 数据集动作形状与模型输出不匹配')
    return (prediction - batch['action']).square()


def train(c):
    if any(type(n) is not int or n < 1 for n in (c.train.steps, c.train.checkpoint_every)):
        raise ValueError('train.steps 和 train.checkpoint_every 必须为正整数')
    torch.manual_seed(c.seed)
    ds = dataset(c)
    parts = split(ds, c)
    ids = set(parts['train'])
    indices = [i for i, e in enumerate(ds.hf_dataset['episode_index']) if int(e) in ids]
    sample = ds[indices[0]]
    keys = camera_keys(ds, sample)
    if not keys and c.camera['keys']:
        raise ValueError('缺少相机 feature：数据集没有 image 或 video 字段')
    dims = (sample['observation.state'].numel(), sample['action'].numel(), keys)
    model = BC(*dims).to(c.train.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=c.train.lr)

    loader = DataLoader(Subset(ds, indices), batch_size=c.train.batch_size, shuffle=True)

    step = _resume(c, dims, parts, model, optimizer) if c.train.resume else 0
    model.train()
    path = snapshot(c)
    checkpoints = new_model_directory(c, path) / 'checkpoints'
    checkpoints.mkdir(parents=True)
    (path / 'split.json').write_text(json.dumps(parts))

    val_ids = set(parts['val'])
    val = DataLoader(
        Subset(ds, [i for i, e in enumerate(ds.hf_dataset['episode_index']) if int(e) in val_ids]),
        batch_size=c.train.batch_size,
    )

    def save():
        model.eval()
        total = count = 0
        with torch.no_grad():
            for batch in val:
                batch = {key: batch[key].to(c.train.device) for key in ['observation.state', 'action', *keys]}
                total += _squared_error(model, batch).sum().item()
                count += batch['action'].numel()
        if not count or not math.isfinite(total):
            raise ValueError('BC 验证集为空或误差非有限，未保存权重')
        _check_optimizer(optimizer)
        weights = model.state_dict()
        if any(not torch.isfinite(value).all() for value in weights.values()):
            raise ValueError('BC 模型权重包含非有限值，未保存权重')
        # 同一文件系统内原子发布，扫描时跳过未写完的隐藏目录。
        with TemporaryDirectory(dir=checkpoints, prefix='.tmp-') as folder:
            staged = Path(folder) / 'bc.pt'
            torch.save({
                'dims': dims,
                'weights': weights,
                'optimizer': optimizer.state_dict(),
                'step': step,
                'split': parts,
            }, staged)
            target = checkpoints / f'{step:06d}'
            target.mkdir()
            staged.replace(target / 'bc.pt')
        # 作业日志用于实时显示。模型目录只保留本次训练的记录，续训时不混入旧指标。
        line = json.dumps({'step': step, 'val_mse': total / count}) + '\n'
        for directory in (path, checkpoints.parent):
            with (directory / 'metrics.jsonl').open('a', encoding='utf-8') as file:
                file.write(line)
        model.train()

    while step < c.train.steps:
        for batch in loader:
            batch = {key: batch[key].to(c.train.device) for key in ['observation.state', 'action', *keys]}
            loss = _squared_error(model, batch).mean()
            if not torch.isfinite(loss):
                raise ValueError('BC 训练误差非有限，请检查数据集和学习率')
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            step += 1
            if step % 100 == 0:
                print(step, float(loss.detach()))
            if step % c.train.checkpoint_every == 0 or step == c.train.steps:
                save()
            if step >= c.train.steps:
                break
