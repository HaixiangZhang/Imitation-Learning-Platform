"""只读取设备容量、模型结构及数据集元数据，不分配训练张量。"""

import json
import math
import os
from importlib import metadata
from pathlib import Path

import yaml

from ..accelerator import cuda_possible
from ... import models
from ...config import load
from ...policies.gpu_plan import gpu_memory
from ...paths import CONFIG_DIR, resolve_path

MIB = 1024 ** 2


def hardware() -> tuple[str, str, int, int, list[dict]]:
    """与训练进程默认设备一致。可用显存每次重新读取。"""
    if cuda_possible():
        try:
            import torch
            if torch.cuda.is_available():
                cards = []
                for index, free, total in gpu_memory(torch.cuda):
                    try:
                        name = torch.cuda.get_device_name(index)
                    except (RuntimeError, OSError, AssertionError):
                        name = f'GPU {index}'
                    cards.append(dict(index=index, name=name, free_mib=free // MIB, total_mib=total // MIB))
                if cards:
                    # Single-device training uses logical cuda:0 without remapping.
                    for card in cards:
                        if card['index'] == 0:
                            return 'cuda', card['name'], card['free_mib'], card['total_mib'], cards
                    return 'cuda', '默认 GPU 不可读', 0, 0, cards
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
    return 'cpu', f'CPU · {os.cpu_count() or 1} 线程', free, total, []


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


def _shard_blocker(config, allowed, cards, weights, base):
    if config.policy.name != 'smolvla' or config.backend.train_command != 'lerobot-train':
        return '模型分片仅支持内置 SmolVLA 训练。'
    if not allowed or config.train.extra or config.train.resume:
        return '请先清空续训路径与高级覆盖，再估算分片。'
    if len(cards) < 2:
        return '双卡分片需要两张可读取显存的 CUDA 卡。'
    if not weights:
        return '请先选择可用的 SmolVLA 底模，才能估算分片。'
    if base.get('use_peft') or base.get('compile_model'):
        return '模型分片需要关闭 PEFT 与模型编译。'
    try:
        if metadata.version('lerobot') == '0.6.0':
            return None
    except metadata.PackageNotFoundError:
        pass
    return '模型分片需要安装 LeRobot 0.6.0。'


def _plan(config, cards, free, rules, profile, weights, sample, sharding, allowed, base, reasons, warnings):
    """Return mode, logical indices and global batch. An empty batch blocks application."""
    fraction = rules['usable_fraction']
    fixed = profile['fixed']

    def capacity(memory, cap):
        possible = min(cap, int((memory * fraction - fixed - weights) // sample))
        return 1 << (possible.bit_length() - 1) if possible > 0 else 0

    if not cards and not sharding:
        batch = capacity(free, rules['cpu_batch_cap'])
        if not batch:
            warnings.append('可用内存不足或不可读，无法给出可靠批量。')
        return 'cpu', [], batch
    cap = profile['batch_cap']
    single = capacity(free, cap) if cards else 0
    batch, selected = single, [0]
    policy = config.policy.name
    if not sharding and len(cards) > 1:
        if policy == 'bc' or config.backend.train_command == 'lerobot-train':
            # Each prefix matches exactly the cards plan_gpus will select.
            for n, card in enumerate(cards[1:], 2):
                per_card = capacity(card['free_mib'], cap)
                if not per_card:
                    break
                if n * per_card > batch:
                    batch = n * per_card
                    selected = [gpu['index'] for gpu in cards[:n]]
            reasons.append(f'默认单卡可用批量约 {single}。多卡按空闲显存从高到低选取，'
                           '每卡都要容纳完整模型。比较各组全局批量，相同时优先少用卡。')
        else:
            warnings.append('自定义训练入口不支持多卡，仅估算默认单卡。')
    if batch and not sharding:
        if len(selected) == 1:
            return 'single', selected, batch
        reasons.append(f'入选卡中最少空闲 {cards[len(selected)-1]["free_mib"]} MiB，'
                       f'每卡 {batch // len(selected)} 个样本。启动时会重新选卡，批量增加不保证等比例提速。')
        return 'parallel', selected, batch

    if sharding or policy == 'smolvla':
        blocker = _shard_blocker(config, allowed, cards, weights, base)
        if blocker:
            warnings.append(blocker)
        else:
            share = rules.get('shard_weight_fraction', 0.6)
            required = math.ceil((fixed + weights * share + sample) / fraction)
            reasons.append(f'双卡分片按每卡 {share:.0%} 模型状态、完整单样本激活及框架开销估算，'
                           f'每张卡需空闲约 {required} MiB。')
            if cards[1]['free_mib'] >= required:
                if not sharding:
                    reasons.append('默认单卡和数据并行无法容纳完整模型与一个样本，建议尝试分片。')
                warnings.append('实验性分片从全局批量 1 开始。分层可能不均，请预留 CPU 内存并短跑验证。')
                return 'sharded', [card['index'] for card in cards[:2]], 1
            warnings.append('预计分片后仍有显存不足的风险，请释放显存或减少视觉输入。')
    if not sharding:
        warnings.append('预计默认单卡和可用的并行方案都无法容纳一个完整样本，请释放显存或调整可见设备。')
    return 'unavailable', [], 0


def recommend(policy: str, pretrained: str | None, root: str | None, train_fraction: float | None = None,
              *, sharding: bool = False, allow_sharding: bool = True) -> dict:
    rules = yaml.safe_load((CONFIG_DIR / 'recommend/default.yaml').read_text())
    if policy not in rules['profiles']:
        raise ValueError('未知训练策略')
    config = load(['policy=' + policy])
    profile = rules['profiles'][policy]
    device, name, free, total, cards = hardware()
    reasons = [f'按各设备可用容量的 {rules["usable_fraction"]:.0%} 估算。']
    if device == 'cpu':
        reasons.append(f'{name}，可用 / 总内存 {free} / {total} MiB。')
    warnings = []
    if device == 'cpu':
        warnings.append('未检测到可用 CUDA，CPU 仅建议小规模验证，部分策略可能不支持。')
    base = {}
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
    weights = size * profile['weight_factor']
    state = f'完整模型状态约 {weights:.0f} MiB' if weights else '未计额外底模权重'
    reasons.append(f'框架预留 {profile["fixed"]} MiB，每样本约 {sample} MiB，{state}。')
    mode, selected, batch = _plan(config, cards, free, rules, profile, weights, sample, sharding,
                                  allow_sharding, base, reasons, warnings)
    result = dict(gpus=cards, selected_gpus=selected, reasons=reasons, warnings=warnings)
    if not batch:
        return dict(result, mode='unavailable', values={}, summary='当前条件下暂无可应用的建议')
    frames = info.get('total_frames')
    steps = config.train.steps
    if type(frames) is int and 0 < frames <= 10**10:
        fraction = train_fraction or config.dataset.train_fraction
        steps = min(steps, math.ceil(frames * fraction * profile['epochs'] / batch))
        reasons.append(f'{count} 路视觉输入，{frames} 帧，按训练比例 {fraction:.1%} 和 {profile["epochs"]} 轮估算，上限 {config.train.steps} 步。')
    else:
        warnings.append('未读到有效帧数，沿用策略默认步数。')
    interval = max(1, min(config.train.checkpoint_every, steps // rules['checkpoint_count']))
    reasons.append('学习率取底模或策略预设。请先短跑验证峰值显存和损失。')
    values = {'train.device': device, 'train.batch_size': batch, 'train.steps': steps,
              'train.gpu_count': len(selected) or 1, 'train.lr': lr, 'train.checkpoint_every': interval}
    if policy == 'smolvla':
        values['train.model_sharding'] = mode == 'sharded'
    summary = {
        'parallel': f'{policy} · 每张卡各加载一份完整模型',
        'sharded': f'{policy} · 视觉语言层和动作专家层按层切分',
        'single': f'{policy} · 使用默认设备 GPU 0',
        'cpu': f'{policy} · {name}',
    }[mode]
    return dict(result, mode=mode, values=values, summary=summary)
