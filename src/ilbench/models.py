import json
import os
import re
import sys
from pathlib import Path

from .config import load
from .hub import local_path
from .model_scan import WEIGHTS as WEIGHT_FILES, dependency_warning, is_smolvlm, model_size, resume_size, teacher_size
from .paths import PROJECT_ROOT, VAR_DIR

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
SKIP_DIRS = frozenset({'lerobot', 'hub'})


def inspect(name, value, local_roots=()):
    value = str(value)
    path = local_path(value)
    if not path.exists():
        first = Path(value).parts[0] if value else ''
        looks_local = value.startswith(('.', '/', '~')) or first in local_roots
        if HUB_ID.fullmatch(value) and not looks_local:
            hint = (
                f'这是 Hugging Face 仓库 ID，离线模式下不会自动下载。请在有网机器执行 '
                f'`hf download {value} --local-dir models/{value.split("/")[-1]}`，'
                '再把配置改为该本地目录。'
            )
        else:
            hint = '本地路径不存在。若尚未下载，请在有网机器用 hf download <仓库ID> --local-dir <该目录>。'
        return {'name': name, 'path': str(path), 'status': 'missing', 'detail': hint}
    if path.is_file():
        return {'name': name, 'path': str(path), 'status': 'ok', 'detail': '本地文件存在'}
    missing = [f for f in ('config.json',) if not (path / f).is_file()]
    if not any((path / f).is_file() for f in WEIGHT_FILES):
        missing.append('权重文件 (' + ' / '.join(WEIGHT_FILES) + ')')
    if missing:
        return {'name': name, 'path': str(path), 'status': 'incomplete', 'detail': '目录缺少: ' + ', '.join(missing)}
    return {'name': name, 'path': str(path), 'status': 'ok', 'detail': '本地模型目录包含 config.json 与权重'}


def _checked(name, path, check):
    item = {'name': name, 'path': str(path), 'size_bytes': 0}
    try:
        item['size_bytes'] = check()
    except FileNotFoundError as exc:
        return {**item, 'status': 'missing', 'detail': str(exc)}
    except (ValueError, OSError, RuntimeError, OverflowError) as exc:
        return {**item, 'status': 'incomplete', 'detail': str(exc)}
    message = '检查点结构通过快检' if name in ('train.resume', 'train.distill_teacher') else '本地模型目录包含 config.json 与权重'
    return {**item, 'status': 'ok', 'detail': message}


def inspect_pretrained(policy: str, value, root=None) -> dict:
    base = Path(root) if root is not None else PROJECT_ROOT
    folder = base / MODELS_DIR
    path = _resolve(value, base)

    def check():
        if (not path.is_relative_to(folder) or folder.is_symlink()
                or not path.resolve().is_relative_to(folder.resolve())):
            raise ValueError('底模必须位于项目 models/ 目录中')
        parts = path.relative_to(folder).parts
        if not parts or any(_skip(part) or folder.joinpath(*parts[:i]).is_symlink()
                            for i, part in enumerate(parts, 1)):
            raise ValueError('请选择 models/ 下的模型子目录')
        if not path.exists():
            raise FileNotFoundError('本地路径不存在，请检查 models/ 下的底模目录')
        return model_size(path, policy)

    result = _checked('policy.pretrained', path, check)
    if result['status'] == 'ok' and policy == 'smolvla':
        try:
            warning = dependency_warning(path, folder)
        except (OSError, ValueError, RuntimeError):
            warning = '无法核对视觉语言模型的离线缓存'
        if warning:
            result['warning'] = warning
            result['detail'] += '。' + warning
    return result


def inspect_resume(policy: str, value, root=None) -> dict:
    path = _resolve(value, root if root is not None else PROJECT_ROOT)
    return _checked('train.resume', path, lambda: resume_size(path, policy))


FIELDS = {
    'train': {
        'policy.pretrained': lambda c: c.policy.pretrained,
        'train.resume': lambda c: c.train.resume,
        'train.distill_teacher': lambda c: getattr(c.train, 'distill_teacher', None),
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


def _candidates(root, policy) -> list[dict]:
    """列出 models/ 下可用的模型目录；目录不存在时返回空列表。"""
    folder = Path(root) / MODELS_DIR
    if folder.is_symlink() or not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name):
        if not path.is_dir() or _skip(path.name):
            continue
        if policy == 'smolvla' and is_smolvlm(path):
            # 配套视觉语言模型不参与策略底模选择。
            continue
        item = inspect_pretrained(policy, path, root)
        if item['status'] not in {'ok', 'incomplete'}:
            continue
        found.append({**item, 'name': path.name, 'path': _relative(path, root)})
    return found


def _suggested(policy: str, pretrained: str, configured, expected, candidates) -> str | None:
    if configured is not None and configured['status'] == 'ok':
        return pretrained
    if expected and any(item['path'] == expected and item['status'] == 'ok' for item in candidates):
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
    configured = inspect_pretrained(name, value, base) if value else None
    candidates = _candidates(base, name)
    return {
        'policy': name,
        'expected': expected,
        'suggested': _suggested(name, value, configured, expected, candidates),
        'configured': configured,
        'candidates': candidates,
        'needs_pretrained': expected is not None,
    }


def _last_alias(step: Path) -> bool:
    """只为已经扫描的同级步数生成别名，不遍历链接目标。"""
    if step.parent.name != 'checkpoints' or not step.name.isdecimal():
        return False
    try:
        target = (step.parent / 'last').readlink()
    except OSError:
        return False
    return target == Path(step.name) or target == step.absolute()


def checkpoints(policy: str, root=None, var_dir=None, train_root=None, *, inference=False) -> dict:
    """推理只校验模型本身，续训另外要求完整的训练状态。"""
    if policy not in EXPECTED_PRETRAINED:
        raise ValueError(f'未知策略：{policy}')
    base = Path(root) if root is not None else PROJECT_ROOT
    var = base / 'var' if root is not None else VAR_DIR
    if var_dir is not None:
        var = Path(var_dir)
    primary = _resolve(train_root or 'outputs/train', base)
    folders = [primary, *(base / name for name in ('models', 'weights', 'checkpoints', 'outputs'))]
    if not var.is_symlink():
        folders.extend(var / name for name in ('jobs', 'outputs', 'weights', 'checkpoints'))
    found = []
    # Track each run independently. Do not follow, repair or create filesystem links.
    last_present = set()
    valid_last = set()
    newest = {}
    visited = set()
    for folder in folders:
        if any(p.is_symlink() for p in (folder, *folder.parents)) or not folder.is_dir():
            continue
        for current, dirs, files in os.walk(folder):
            here = Path(current)
            if here in visited:
                dirs.clear()
                continue
            visited.add(here)
            if here.name == 'checkpoints' and ('last' in dirs or 'last' in files):
                last_present.add(here)
            dirs[:] = [name for name in dirs if not _skip(name) and not (here / name).is_symlink()]
            # 自定义训练根目录只遍历 <模型>/checkpoints/<步数>/pretrained_model，
            # 不递归扫描同目录的任意文件、优化器状态或日志。
            primary_run = folder == primary
            if primary_run:
                parts = here.relative_to(primary).parts
                if len(parts) == 1:
                    dirs[:] = [d for d in dirs if d == 'checkpoints']
                elif len(parts) == 3:
                    dirs[:] = [d for d in dirs if d == 'pretrained_model' and policy != 'bc']
                elif len(parts) >= 4:
                    dirs.clear()
                if len(parts) != (3 if policy == 'bc' else 4):
                    continue
            if policy == 'bc':
                targets = [here / name for name in files if name.endswith('.pt') and not name.startswith('.')]
            elif here.name == 'pretrained_model':
                targets = [here if inference else here / 'train_config.json']
            else:
                continue
            for path in targets:
                if path.is_symlink():
                    continue
                if inference and policy != 'bc':
                    item = _checked('inference.checkpoint', path, lambda: model_size(path, policy))
                else:
                    item = inspect_resume(policy, path, base)
                try:
                    modified = path.lstat().st_mtime_ns
                except OSError:
                    modified = 0
                step = here if policy == 'bc' else here.parent
                choices = [step]
                if item['status'] == 'ok' and _last_alias(step):
                    choices.insert(0, step.parent / 'last')
                for choice in choices:
                    candidate = choice / path.relative_to(step)
                    label = choice.name if policy != 'bc' or choice.name == 'last' else path.name
                    if primary_run:
                        label = f'{choice.parent.parent.name} · {choice.name}'
                    entry = {**item, 'name': label, 'path': _relative(candidate, base)}
                    found.append((not primary_run, -modified, entry))
                    group = choice.parent
                    if group.name != 'checkpoints' or item['status'] != 'ok':
                        continue
                    if choice.name == 'last':
                        valid_last.add(group)
                        entry['latest'] = 'last · 实体目录' if choice == step else f'last → {step.name}'
                    elif choice.name.isdecimal():
                        number = int(choice.name)
                        if group not in newest or number > newest[group][0]:
                            newest[group] = number, choice.name, entry

    for group, (_, step_name, entry) in newest.items():
        if group not in valid_last:
            reason = '不可用' if group in last_present else '缺失'
            entry['latest'] = f'last {reason} · 最新可用步数 {step_name}'
    # Prefer a checked last path or its explicit fallback, even after copying changes mtimes.
    found.sort(key=lambda row: (row[0], 'latest' not in row[2], row[1], row[2]['path']))
    unavailable = sorted(_relative(group / 'last', base) for group in last_present - valid_last
                         if group not in newest)
    return {'policy': policy, 'candidates': [item for _, _, item in found], 'unavailable_last': unavailable}


def check(c, mode=None):
    roots = {'models', Path(str(c.hub.cache_dir or 'models')).parts[0], 'data', 'datasets', 'outputs', 'var'}
    checks = []
    for group in (('train', 'infer') if mode is None else (mode,)):
        for name, get in FIELDS[group].items():
            value = get(c)
            if not value:
                continue
            if name == 'policy.pretrained':
                if not c.train.resume:
                    checks.append(inspect_pretrained(c.policy.name, value))
            elif name == 'train.distill_teacher':
                path = _resolve(value, PROJECT_ROOT)
                checks.append(_checked(name, path, lambda: teacher_size(path)))
            elif name == 'train.resume':
                checks.append(inspect_resume(c.policy.name, value))
            else:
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
