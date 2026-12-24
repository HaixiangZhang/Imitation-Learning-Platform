"""只读快速检查。仅解析元数据，不反序列化模型或执行模型目录中的代码。"""

import argparse
import json
import math
import os
import pickletools
import zipfile
from pathlib import Path

MAX_HEADER = 32 * 1024 * 1024
WEIGHTS = ('model.safetensors', 'model.safetensors.index.json', 'pytorch_model.bin', 'pytorch_model.bin.index.json')
BITS = {
    'BOOL': 8, 'U8': 8, 'I8': 8, 'F8_E4M3': 8, 'F8_E5M2': 8, 'F8_E8M0': 8,
    'U16': 16, 'I16': 16, 'F16': 16, 'BF16': 16, 'U32': 32, 'I32': 32,
    'F32': 32, 'U64': 64, 'I64': 64, 'F64': 64, 'C64': 64, 'F4': 4,
}


def _file(folder: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError('权重索引或处理器包含非法文件名')
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'缺少普通文件 {name}')
    with path.open('rb') as f:
        prefix = f.read(64)
    if not prefix:
        raise ValueError(f'{name} 是空文件')
    if prefix.startswith(b'version https://git-lfs.github.com/spec/'):
        raise ValueError(f'{name} 仅有 Git LFS 指针，请下载真实权重')
    return path


def _json(folder: Path, name: str, expected=dict):
    path = _file(folder, name)
    if path.stat().st_size > MAX_HEADER:
        raise ValueError(f'{name} 超过快速检查大小限制')
    try:
        data = json.loads(path.read_bytes())
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'{name} 不是有效 JSON') from exc
    if not isinstance(data, expected):
        raise ValueError(f'{name} 结构不正确')
    return data


def _safetensors(path: Path) -> set[str]:
    size = path.stat().st_size
    with path.open('rb') as f:
        length = int.from_bytes(f.read(8), 'little')
        if not 0 < length <= min(MAX_HEADER, size - 8):
            raise ValueError(f'{path.name} 权重头无效或文件已截断')
        try:
            header = json.loads(f.read(length))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f'{path.name} 权重头无效') from exc
    if not isinstance(header, dict):
        raise ValueError(f'{path.name} 权重头格式错误')
    header.pop('__metadata__', None)
    spans = []
    for tensor in header.values():
        if not isinstance(tensor, dict):
            raise ValueError(f'{path.name} 张量信息错误')
        shape, offsets = tensor.get('shape'), tensor.get('data_offsets')
        bits = BITS.get(str(tensor.get('dtype')))
        if (not isinstance(shape, list) or not isinstance(offsets, list) or len(offsets) != 2
                or not bits or len(shape) > 128 or any(type(i) is not int or i < 0 for i in shape + offsets)
                or (offsets[1] - offsets[0]) * 8 != math.prod(shape) * bits):
            raise ValueError(f'{path.name} 张量形状、类型或长度无效')
        spans.append(offsets)
    cursor = 0
    for start, end in sorted(spans):
        if start != cursor:
            raise ValueError(f'{path.name} 权重区间不连续')
        cursor = end
    if not cursor or cursor + length + 8 != size:
        raise ValueError(f'{path.name} 权重缺失或文件已截断')
    return set(header)


def _torch_archive(path: Path, *, bc: bool = False, teacher: bool = False) -> None:
    # torch.save 的 zip 尾部目录和 pickle 操作码可静态检查，绝不调用 pickle.load/torch.load。
    try:
        with zipfile.ZipFile(path) as archive:
            files = archive.namelist()
            meta = next((name for name in files if name.endswith('/data.pkl')), None)
            if not meta or not any('/data/' in name for name in files):
                raise ValueError('缺少张量或元数据')
            if bc or teacher:
                if archive.getinfo(meta).file_size > MAX_HEADER:
                    raise ValueError('元数据过大')
                names = {arg for _, arg, _ in pickletools.genops(archive.read(meta)) if isinstance(arg, str)}
                required = {'dims', 'weights', 'split'}
                if not teacher:
                    required.update({'optimizer', 'step'})
                if not required <= names:
                    raise ValueError('缺少 BC 教师字段' if teacher else '缺少 BC 续训字段')
    except (zipfile.BadZipFile, ValueError, RuntimeError, EOFError, IndexError) as exc:
        raise ValueError(f'{path.name} 无法确认 PyTorch 归档完整性：{exc}') from exc


def _weights(folder: Path, name: str) -> int:
    if name.endswith('.index.json'):
        index = _json(folder, name).get('weight_map')
        if not isinstance(index, dict) or not index or not all(isinstance(v, str) for v in index.values()):
            raise ValueError(f'{name} 缺少有效的 weight_map')
    else:
        index = {'': name}
    shards = {}
    for key, shard in index.items():
        shards.setdefault(shard, set()).add(key)
    total = 0
    for shard, keys in shards.items():
        path = _file(folder, shard)
        if name.startswith('model.safetensors'):
            names = _safetensors(path)
            if name.endswith('.json') and not keys <= names:
                raise ValueError(f'{shard} 缺少索引引用的张量')
        else:
            _torch_archive(path)
        total += path.stat().st_size
    return total


def is_smolvlm(folder: Path) -> bool:
    if folder.is_symlink():
        return False
    try:
        return _json(folder, 'config.json').get('model_type') == 'smolvlm'
    except (OSError, ValueError):
        return False


def _compatible(policy: str, config: dict) -> None:
    kind = config.get('type') or config.get('model_type')
    valid = {'groot', 'groot_n15', 'gr00t_n1_5', 'gr00t_n1_5_model'} if policy == 'groot_n15' else {policy}
    if str(kind).lower() not in valid:
        raise ValueError(f'模型类型 {kind or "未知"} 与当前策略 {policy} 不匹配')


def model_size(folder: Path, policy: str | None = None) -> int:
    """校验底模与引用的处理器文件，返回模型权重总字节数。"""
    config = _json(folder, 'config.json')
    if policy:
        _compatible(policy, config)
    weight = next((name for name in WEIGHTS if (folder / name).is_file()), None)
    if not weight:
        raise ValueError('缺少模型权重或分片索引')
    total = _weights(folder, weight)
    for name in ('policy_preprocessor.json', 'policy_postprocessor.json'):
        if not (folder / name).exists():
            continue
        steps = _json(folder, name).get('steps')
        if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
            raise ValueError(f'{name} 缺少处理器列表')
        for step in steps:
            if step.get('state_file'):
                _safetensors(_file(folder, step['state_file']))
    return total


def dependency_warning(folder: Path, cache_root: Path, *, config=None, processor_steps=None) -> str:
    """只核对 SmolVLA 引用的离线依赖，不联网、不加载权重。"""
    if config is None:
        config = _json(folder, 'config.json')
    model_id = config.get('vlm_model_name')
    if not isinstance(model_id, str) or not model_id:
        return ''
    processor = folder / 'policy_preprocessor.json'
    if processor_steps is None and processor.is_file():
        processor_steps = _json(folder, processor.name).get('steps', [])
    if processor_steps:
        for step in processor_steps:
            if step.get('registry_name') == 'tokenizer_processor':
                settings = step.get('config')
                if not isinstance(settings, dict):
                    return '请检查 policy_preprocessor.json 中的分词器配置。'
                tokenizer = settings.get('tokenizer_name')
                if tokenizer and tokenizer != model_id:
                    return '视觉模型与分词器引用不同，请核对 vlm_model_name 与 tokenizer_name 两处路径。'
    cache = Path(os.environ.get('HF_HUB_CACHE') or os.environ.get('HUGGINGFACE_HUB_CACHE')
                 or Path(os.environ.get('HF_HOME') or cache_root) / 'hub')
    local = Path(model_id)
    if not local.is_absolute():
        local = cache_root.parent / local
    if not local.is_dir():
        if len(model_id.split('/')) != 2 or any(part in ('', '.', '..') for part in model_id.split('/')):
            return f'找不到本地视觉语言模型 {model_id}'
        repo = cache / ('models--' + model_id.replace('/', '--'))
        try:
            revision = (repo / 'refs/main').read_text().strip()
        except (OSError, UnicodeError):
            revision = ''
        if not revision or not revision.isalnum():
            sibling = cache_root / model_id.split('/')[-1]
            if sibling.is_dir() and not sibling.is_symlink():
                return (f'已发现 models/{sibling.name}，无需移动。'
                        '请展开「模型目录结构建议」，保存配套模型路径。')
            return f'当前离线缓存未找到 {model_id}，请先准备视觉语言模型与处理器。'
        local = repo / 'snapshots' / revision
    required = [('config.json',), ('tokenizer.json', 'tokenizer.model'),
                ('preprocessor_config.json', 'processor_config.json')]
    if config.get('load_vlm_weights', True):
        required.append(WEIGHTS)
    missing = [names[0] for names in required if not any((local / name).is_file() for name in names)]
    return f'{model_id} 离线依赖缺失，请检查 {", ".join(missing)}' if missing else ''


def teacher_size(path: Path) -> int:
    _torch_archive(_file(path.parent, path.name), teacher=True)
    return path.stat().st_size


def resume_size(path: Path, policy: str) -> int:
    if policy == 'bc':
        if path.suffix != '.pt':
            raise ValueError('BC 续训需要 .pt 检查点')
        _torch_archive(_file(path.parent, path.name), bc=True)
        return path.stat().st_size
    if path.name != 'train_config.json' or path.parent.name != 'pretrained_model':
        raise ValueError('续训请选择 pretrained_model/train_config.json')
    state = path.parent.parent / 'training_state'
    if path.parent.is_symlink() or state.is_symlink():
        raise ValueError('检查点目录不能是符号链接')
    train = _json(path.parent, path.name)
    if not isinstance(train.get('policy'), dict):
        raise ValueError('train_config.json 缺少策略配置')
    _compatible(policy, train['policy'])
    total = model_size(path.parent, policy)
    step = _json(state, 'training_step.json').get('step')
    if type(step) is not int or step < 0:
        raise ValueError('训练步数无效')
    for name in ('rng_state.safetensors', 'optimizer_state.safetensors'):
        _safetensors(_file(state, name))
    if not _json(state, 'optimizer_param_groups.json', list):
        raise ValueError('缺少优化器参数组')
    if train.get('scheduler') is not None:
        _json(state, 'scheduler_state.json')
    return total


def main(argv=None) -> int:
    from .models import EXPECTED_PRETRAINED, scan

    parser = argparse.ArgumentParser(description='只读快检 models/ 下的本地底模和分片，不加载模型')
    parser.add_argument('--policy', required=True, choices=sorted(EXPECTED_PRETRAINED))
    args = parser.parse_args(argv)
    result = scan(args.policy)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if any(item['status'] == 'ok' for item in result['candidates']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
