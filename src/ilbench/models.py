import json
import re
import sys
from pathlib import Path

from .config import load
from .hub import local_path
from .paths import PROJECT_ROOT

WEIGHT_FILES = (
    'model.safetensors',
    'pytorch_model.bin',
    'model.safetensors.index.json',
    'pytorch_model.bin.index.json',
)
HUB_ID = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')
MODELS_DIR = 'models'
# 微调需要本地底模的策略 -> 约定的默认目录；不需要底模的策略映射为 None。
EXPECTED_PRETRAINED = {
    'act': None,
    'bc': None,
    'groot_n15': 'models/GR00T-N1.5-3B',
    'pi05': 'models/pi05_base',
    'smolvla': 'models/smolvla_base',
}
# lerobot 会把缓存写在 models/lerobot，不是可用的模型目录。
SKIP_DIRS = frozenset({'lerobot'})


def inspect(name, value, local_roots=()):
    value = str(value)
    path = local_path(value)
    if not path.exists():
        first = Path(value).parts[0] if value else ''
        looks_local = value.startswith(('.', '/', '~')) or first in local_roots
        if HUB_ID.fullmatch(value) and not looks_local:
            hint = (
                f'这是 Hugging Face 仓库 ID，离线模式下不会自动下载。请在有网机器执行 '
                f'`huggingface-cli download {value} --local-dir models/{value.split("/")[-1]}`，'
                '再把配置改为该本地目录。'
            )
        else:
            hint = '本地路径不存在。若尚未下载，请在有网机器用 huggingface-cli download <仓库ID> --local-dir <该目录>。'
        return {'name': name, 'path': str(path), 'status': 'missing', 'detail': hint}
    if path.is_file():
        return {'name': name, 'path': str(path), 'status': 'ok', 'detail': '本地文件存在'}
    missing = [f for f in ('config.json',) if not (path / f).is_file()]
    if not any((path / f).is_file() for f in WEIGHT_FILES):
        missing.append('权重文件 (' + ' / '.join(WEIGHT_FILES) + ')')
    if missing:
        return {'name': name, 'path': str(path), 'status': 'incomplete', 'detail': '目录缺少: ' + ', '.join(missing)}
    return {'name': name, 'path': str(path), 'status': 'ok', 'detail': '本地模型目录包含 config.json 与权重'}


FIELDS = {
    'train': {
        'policy.pretrained': lambda c: c.policy.pretrained,
        'train.resume': lambda c: c.train.resume,
    },
    'infer': {
        'inference.checkpoint': lambda c: c.inference.checkpoint,
    },
}


def _resolve(value, root) -> Path:
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else Path(root) / path


def _skip(name: str) -> bool:
    return name.startswith('.') or name in SKIP_DIRS


def _relative(path: Path, root) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _candidates(root) -> list[dict]:
    """列出 models/ 下可用的模型目录；目录不存在时返回空列表。"""
    folder = Path(root) / MODELS_DIR
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name):
        if not path.is_dir() or _skip(path.name):
            continue
        item = inspect(path.name, path)
        if item['status'] not in {'ok', 'incomplete'}:
            continue
        found.append({**item, 'path': _relative(path, root)})
    return found


def _suggested(policy: str, pretrained: str, configured, expected, candidates, root) -> str | None:
    if configured is not None and configured['status'] == 'ok':
        return pretrained
    if expected and inspect(expected, _resolve(expected, root))['status'] == 'ok':
        return expected
    matches = [item for item in candidates if item['status'] == 'ok' and policy.lower() in item['name'].lower()]
    if len(matches) == 1:
        return matches[0]['path']
    return None


def scan(policy_name, pretrained=None, root=None) -> dict:
    """扫描 models/ 下已安装的模型，给出该策略 pretrained 的建议；只读本地目录，不联网。"""
    name = str(policy_name or '').strip()
    if name not in EXPECTED_PRETRAINED:
        raise ValueError(f'未知策略：{policy_name!r}；可用策略：{", ".join(sorted(EXPECTED_PRETRAINED))}')
    base = Path(root) if root is not None else PROJECT_ROOT
    expected = EXPECTED_PRETRAINED[name]
    value = '' if pretrained is None else str(pretrained).strip()
    configured = inspect('policy.pretrained', _resolve(value, base), (MODELS_DIR,)) if value else None
    candidates = _candidates(base)
    return {
        'policy': name,
        'expected': expected,
        'suggested': _suggested(name, value, configured, expected, candidates, base),
        'configured': configured,
        'candidates': candidates,
        'needs_pretrained': expected is not None,
    }


def check(c, mode=None):
    roots = {'models', Path(str(c.hub.cache_dir or 'models')).parts[0], 'data', 'datasets', 'outputs', 'var'}
    checks = []
    for group in (('train', 'infer') if mode is None else (mode,)):
        for name, get in FIELDS[group].items():
            value = get(c)
            if value:
                checks.append(inspect(name, value, roots))
    return {'ok': all(x['status'] == 'ok' for x in checks), 'checks': checks}


def require(c, mode=None):
    report = check(c, mode)
    if not report['ok']:
        lines = [f"{x['name']}: {x['detail']} (path={x['path']})" for x in report['checks'] if x['status'] != 'ok']
        raise ValueError('本地模型文件检查未通过，已阻止启动:\n' + '\n'.join(lines))


def main(argv=None):
    c = load(argv)
    report = check(c)
    print('policy =', c.policy.name)
    print('hub.offline =', c.hub.offline, '| hub.cache_dir =', c.hub.cache_dir)
    if not report['checks']:
        if c.policy.name in ('pi05', 'groot_n15'):
            print('未配置 policy.pretrained；这两个策略微调前需把本地 base 权重目录写入配置。')
        else:
            print('当前策略无需预训练权重或 checkpoint（例如 BC/ACT 从零训练）。')
    for item in report['checks']:
        print(f"[{item['status']}] {item['name']} -> {item['path']}: {item['detail']}")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
