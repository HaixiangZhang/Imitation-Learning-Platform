"""只读取设备容量、模型结构及数据集元数据，不分配训练张量。"""

import json
import math
import os
from pathlib import Path

import yaml

from ..accelerator import cuda_possible
from ... import models
from ...config import load
from ...paths import CONFIG_DIR, resolve_path

MIB = 1024 ** 2


def hardware() -> tuple[str, str, int, int]:
    """与训练进程默认设备一致。可用显存每次重新读取。"""
    if cuda_possible():
        try:
            import torch
            if torch.cuda.is_available():
                free, total = torch.cuda.mem_get_info()
                return 'cuda', torch.cuda.get_device_name(), free // MIB, total // MIB
        except (ImportError, RuntimeError, OSError, AssertionError):
            pass
    free = total = 0
    try:
        page = os.sysconf('SC_PAGE_SIZE')
        total = page * os.sysconf('SC_PHYS_PAGES') // MIB
        free = page * os.sysconf('SC_AVPHYS_PAGES') // MIB
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                free = int(line.split()[1]) // 1024
    except (OSError, ValueError, AttributeError):
        pass
    return 'cpu', f'CPU · {os.cpu_count() or 1} 线程', free, total


def _metadata(path: Path) -> dict:
    try:
        if path.is_file() and path.stat().st_size <= 4 * MIB:
            info = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(info, dict):
                return info
    except (ValueError, OSError, RecursionError):
        pass
    return {}


def _visuals(info: dict) -> tuple[int, int]:
    pixels = count = 0
    features = info.get('features')
    if isinstance(features, dict):
        for spec in features.values():
            if not isinstance(spec, dict) or spec.get('dtype') not in ('video', 'image'):
                continue
            count += 1
            shape = spec.get('shape')
            if isinstance(shape, list) and len(shape) >= 2 and all(type(n) is int and 0 < n <= 65536 for n in shape):
                width, height = sorted(shape)[-2:]
                pixels += width * height
    return count, pixels


def recommend(policy: str, pretrained: str | None, root: str | None, train_fraction: float | None = None) -> dict:
    rules = yaml.safe_load((CONFIG_DIR / 'recommend/default.yaml').read_text())
    if policy not in rules['profiles']:
        raise ValueError('未知训练策略')
    config = load(['policy=' + policy])
    profile = rules['profiles'][policy]
    device, name, free, total = hardware()
    reasons = [f'{name}，可用 / 总容量 {free} / {total} MiB，按可用容量的 {rules["usable_fraction"]:.0%} 估算。']
    warnings = []
    if device == 'cpu':
        warnings.append('未检测到可用 CUDA，CPU 仅建议小规模验证，部分策略可能不支持。')
    size = 0
    lr = profile['lr']
    if pretrained and policy != 'bc':
        item = models.inspect_pretrained(policy, pretrained)
        if item['status'] != 'ok':
            warnings.append(f"底模不可用，暂按策略估算。{item['detail']}")
        else:
            size = item['size_bytes'] / MIB
            base = _metadata(resolve_path(pretrained) / 'config.json')
            model_lr = base.get('optimizer_lr')
            if type(model_lr) in (int, float) and 0 < model_lr <= 0.01:
                lr = model_lr
            reasons.append(f'底模权重 {size:.0f} MiB，按 {profile["weight_factor"]} 倍估计参数、梯度和优化器占用。')
            if item.get('warning'):
                warnings.append(item['warning'])
    elif models.EXPECTED_PRETRAINED[policy]:
        warnings.append('尚未选择所需底模，选择后会重新估算显存。')
    info = _metadata(resolve_path(root) / 'meta/info.json') if root else {}
    count, pixels = _visuals(info)
    scale = max(1, count, pixels / rules['reference_pixels'])
    sample = math.ceil(profile['sample'] * scale)
    available = free * rules['usable_fraction'] - profile['fixed'] - size * profile['weight_factor']
    cap = profile['batch_cap'] if device == 'cuda' else rules['cpu_batch_cap']
    possible = min(cap, int(available // sample))
    if possible < 1:
        warnings.append('预计单样本也可能超出可用容量，请先释放资源或改用更小策略。')
    batch = 1 << (max(1, possible).bit_length() - 1)
    frames = info.get('total_frames')
    steps = config.train.steps
    if type(frames) is int and 0 < frames <= 10**10:
        fraction = train_fraction or config.dataset.train_fraction
        steps = min(steps, math.ceil(frames * fraction * profile['epochs'] / batch))
        reasons.append(f'{count} 路视觉输入，{frames} 帧，按训练比例 {fraction:.1%} 和 {profile["epochs"]} 轮估算，上限 {config.train.steps} 步。')
    else:
        warnings.append('未读到有效帧数，沿用策略默认步数。')
    interval = max(1, min(config.train.checkpoint_every, steps // rules['checkpoint_count']))
    reasons.append(f'{policy} 每样本约 {sample} MiB，学习率取底模或策略预设。请先短跑验证峰值显存和损失。')
    return {
        'values': {'train.device': device, 'train.batch_size': batch, 'train.steps': steps,
                   'train.lr': lr, 'train.checkpoint_every': interval},
        'summary': f'{name} · {policy} · 建议 batch {batch}',
        'reasons': reasons, 'warnings': warnings,
    }
