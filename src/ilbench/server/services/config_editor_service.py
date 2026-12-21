"""配置中心：把 configs/ 下的 YAML 组合成可定位、可编辑的源码视图。"""

import hashlib
import os
import shutil
import tempfile
import threading
from copy import deepcopy
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from ...config import source
from ...config.loader import merge_fields, validate
from ...config.snapshot import redact, secret_key
from ...paths import CONFIG_DIR, VAR_DIR
from .config_service import PROTECTED, PROTECTED_PREFIXES

BACKUP_DIR = VAR_DIR / 'config-backups'
GROUP_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-')
SAVE_LOCK = threading.Lock()


class ConfigConflict(RuntimeError):
    def __init__(self, paths):
        self.paths = list(paths)
        super().__init__('配置文件已被其他修改：' + ', '.join(self.paths))


def policies():
    return sorted(path.stem for path in (CONFIG_DIR / 'policy').glob('*.yaml') if not path.name.startswith('.'))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _rel(path: str) -> str:
    raw = str(path).strip().replace('\\', '/')
    if raw.startswith('configs/'):
        raw = raw[len('configs/'):]
    candidate = Path(raw)
    if not raw or candidate.is_absolute() or '..' in candidate.parts:
        raise ValueError('非法配置路径：' + str(path))
    if candidate.suffix not in {'.yaml', '.yml'}:
        raise ValueError('只允许编辑 configs/ 下的 YAML：' + str(path))
    root = CONFIG_DIR.resolve()
    target = (CONFIG_DIR / candidate).resolve()
    if not target.is_relative_to(root):
        raise ValueError('非法配置路径：' + str(path))
    if (CONFIG_DIR / candidate).is_symlink():
        raise ValueError('不允许编辑符号链接：' + str(path))
    if not target.is_file():
        raise ValueError('配置文件不存在：' + str(path))
    return target.relative_to(root).as_posix()


def _check_group(name) -> None:
    if not set(str(name)) <= GROUP_CHARS:
        raise ValueError('非法的配置组：' + str(name))


def _read(rel: str, drafts: dict[str, str]):
    text = drafts.get(rel)
    if text is None:
        path = CONFIG_DIR / rel
        if not path.is_file():
            raise ValueError('缺少配置文件：configs/' + rel)
        text = path.read_text()
    try:
        data = source.parse(text)
    except Exception:
        raise ValueError(f'configs/{rel}: YAML 解析失败，请检查缩进和字段格式') from None
    if not isinstance(data, dict):
        raise ValueError(f'configs/{rel}: 根节点必须是映射')
    # The editor exposes both parsed values and original YAML. Hide a file
    # containing credentials as a whole so saving cannot erase masked values.
    if redact(data) != data:
        if rel in drafts:
            raise ValueError(f'configs/{rel}: 请勿在配置中心写入凭据')
        return source.parse(source.dump(redact(data)))
    return data


def _editor_text(rel: str, text: str) -> str:
    data = source.parse(text)
    if redact(data) != data:
        raise ValueError(f'configs/{rel} 含凭据，只能在本地编辑')
    return text


def _put(items: list, item) -> None:
    for index, current in enumerate(items):
        if current[0] == item[0]:
            items[index] = item
            return
    items.append(item)


def _compose(policy: str, drafts: dict[str, str]):
    """按 loader 的规则组合配置，返回 (config, [(key, rel, data, at_root)])。"""
    root_data = _read('config.yaml', drafts)
    entries = [(key, 'config.yaml', root_data, True) for key in root_data if key != 'defaults']
    config = {key: _plain(root_data[key]) for key in root_data if key != 'defaults'}

    groups = [
        (key, str(value))
        for entry in root_data.get('defaults') or []
        if isinstance(entry, dict)
        for key, value in entry.items()
    ]
    names = dict(groups)
    chosen = policy or names.get('policy')
    if 'policy' in names and chosen:
        groups = [(key, chosen if key == 'policy' else value) for key, value in groups]

    for key, name in groups:
        _check_group(name)
        rel = f'{key}/{name}.yaml'
        data = _read(rel, drafts)
        children = []
        for entry in data.pop('defaults', []) or []:
            if not isinstance(entry, dict):
                continue
            for child, child_name in entry.items():
                child_key, _, package = child.strip('/').partition('@')
                _check_group(child_key)
                _check_group(child_name)
                children.append((child_key, f'{child_key}/{child_name}.yaml', package))
        config[key] = _plain(data)
        _put(entries, (key, rel, data, False))
        for child_key, child_rel, package in children:
            child_data = _read(child_rel, drafts)
            if package == '_here_':
                merge_fields(config[key], _plain(child_data))
                entries.append((key, child_rel, child_data, False))
                continue
            config[child_key] = _plain(child_data)
            _put(entries, (child_key, child_rel, child_data, False))
    return config, entries


def _plain(value):
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    # ruamel 的数值子类带有原始格式，运行时安全校验使用原生 Python 数值。
    if isinstance(value, float):
        return float(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    return value


def _tag(key: str) -> str:
    if key in {'policy', 'processor', 'backend'}:
        return 'policy'
    if key in {'train', 'inference'}:
        return 'tune'
    return 'shared'


def _protected(path: str) -> bool:
    return secret_key(path) or path in PROTECTED or path.startswith(PROTECTED_PREFIXES)


def _param(rel: str, full: tuple[str, ...], local: tuple[str, ...], node: source.Node, usage) -> dict:
    path = '.'.join(full)
    used_by = usage.get(rel, [])
    return {
        'path': path,
        'file': 'configs/' + rel,
        'local_path': '.'.join(local),
        'line': node.line,
        'column': node.column,
        'value': node.value,
        'kind': node.kind,
        'tag': _tag(full[0]),
        'editable': not _protected(path),
        'protected': _protected(path),
        'shared': len(used_by) > 1,
        'used_by': used_by.copy(),
    }


def _collect(entries, usage) -> list[dict]:
    params = []
    for key, rel, data, at_root in entries:
        value = data[key] if at_root else data
        if not isinstance(value, (dict, list)):
            line, column = source.key_position(data, key)
            node = source.Node((key,) if at_root else (), value, source.kind_of(value), line, column)
            params.append(_param(rel, (key,), (key,) if at_root else (), node, usage))
            continue
        for node in source.nodes(value):
            if at_root:
                local = (key,) + node.path
                params.append(_param(rel, local, local, node, usage))
            else:
                params.append(_param(rel, (key,) + node.path, node.path, node, usage))
    return params


def _disk_index():
    # 包含目录和文件身份，原子替换、增删策略和同长度修改都会失效。
    version = []
    for path in sorted(CONFIG_DIR.rglob('*.yaml')):
        if path.name.startswith('.'):
            continue
        try:
            stat = path.stat()
        except OSError:
            # 具体读取错误由该策略的组合过程报告。
            version.append((path, None))
        else:
            version.append((path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
    return _index(tuple(version))


@lru_cache(maxsize=1)
def _index(version):
    compositions, errors = {}, {}
    usage: dict[str, list[str]] = {}
    for name in policies():
        try:
            config, entries = _compose(name, {})
        except (ValueError, OSError, TypeError, AttributeError, RecursionError) as exc:
            errors[name] = str(exc)
            continue
        compositions[name] = config, entries
        for rel in _rels(entries):
            usage.setdefault(rel, []).append(name)
    return compositions, usage, errors


def _selected(policy, compositions, errors):
    if policy in errors:
        raise ValueError(f'策略 {policy} 配置组合失败：{errors[policy]}')
    if policy not in compositions:
        raise ValueError('未知策略：' + policy)
    return compositions[policy]


def _file_entry(rel: str, drafts: dict[str, str]) -> dict:
    disk = (CONFIG_DIR / rel).read_text()
    try:
        _editor_text(rel, disk)
    except ValueError:
        disk = '# 文件包含凭据，请在本地编辑。'
    return {
        'path': 'configs/' + rel,
        'name': rel,
        'content': drafts.get(rel, disk),
        'hash': _sha(disk),
    }


def _rels(entries) -> list[str]:
    rels = []
    for _, rel, _, _ in entries:
        if rel not in rels:
            rels.append(rel)
    return rels


def _policy_variants(compositions):
    """Compare saved scalar values without expanding the writable workspace."""
    values = {}
    for name, (config, _) in compositions.items():
        for node in source.nodes(config):
            if node.kind in ('map', 'list') or any(secret_key(key) for key in node.path):
                continue
            values.setdefault('.'.join(node.path), {})[name] = node.value
    return {path: row for path, row in values.items()
            if len(row) != len(compositions) or len({(type(v), repr(v)) for v in row.values()}) > 1}


def workspace(policy: str) -> dict:
    compositions, usage, errors = _disk_index()
    if not policy:
        defaults = _read('config.yaml', {}).get('defaults', [])
        configured = next((entry['policy'] for entry in reversed(defaults)
                           if isinstance(entry, dict) and 'policy' in entry), '')
        policy = configured if configured in compositions else next(iter(compositions), configured)
    config, entries = _selected(policy, compositions, errors)
    return {
        'policy': policy,
        'policies': sorted(compositions.keys() | errors.keys()),
        'policy_variants': _policy_variants(compositions),
        'policy_errors': errors.copy(),
        'config': deepcopy(config),
        'params': _collect(entries, usage),
        'files': [_file_entry(rel, {}) for rel in _rels(entries)],
    }


def _drafts(files: dict[str, str] | None) -> dict[str, str]:
    drafts = {}
    for path, content in (files or {}).items():
        if not isinstance(content, str):
            raise ValueError('文件内容必须是文本：' + str(path))
        drafts[_rel(path)] = content
    return drafts


def preview(policy: str, files: dict[str, str] | None = None) -> dict:
    compositions, usage, errors = _disk_index()
    if files:
        config, entries = _compose(policy, _drafts(files))
    else:
        config, entries = _selected(policy, compositions, errors)
    validate(config)
    return {'config': deepcopy(config), 'params': _collect(entries, usage), 'policy_errors': errors.copy()}


def patch(file: str, path: str, value, content: str | None = None) -> dict:
    rel = _rel(file)
    text = content if content is not None else (CONFIG_DIR / rel).read_text()
    parts = [part for part in str(path).split('.') if part]
    if not parts:
        raise ValueError('缺少参数路径')
    _editor_text(rel, text)
    updated = _editor_text(rel, source.patch(text, parts, value))
    line, column = _locate(updated, parts)
    return {'content': updated, 'line': line, 'column': column}


def _locate(text: str, parts: list[str]) -> tuple[int, int]:
    data = source.parse(text)
    node = data
    for part in parts:
        node = node[int(part)] if isinstance(node, list) else node[part]
    if isinstance(node, (dict, list)):
        return 0, 0
    parent = data
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    last = int(parts[-1]) if isinstance(parent, list) else parts[-1]
    return source.key_position(parent, last)


def _backup(entries) -> Path:
    return backup_files(entries, CONFIG_DIR, BACKUP_DIR)


def backup_files(entries, root: Path, backup_dir: Path) -> Path:
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    folder = backup_dir / stamp
    suffix = 1
    while folder.exists():
        folder = backup_dir / f'{stamp}-{suffix}'
        suffix += 1
    for rel, _ in entries:
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, target)
    return folder


def _stage(root: Path, rel: str, content: str) -> Path:
    """把内容写入目标同目录的临时文件，沿用原文件权限，返回临时文件路径。"""
    target = root / rel
    handle, temp = tempfile.mkstemp(dir=target.parent, prefix='.config-', suffix=target.suffix)
    path = Path(temp)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.chmod(path, target.stat().st_mode & 0o777)
    except BaseException:
        _discard(path)
        raise
    return path


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _prepare(policy: str, files) -> tuple[list[tuple[str, str]], dict[str, str], dict]:
    """保存前统一校验：workspace 允许范围、YAML 结构、hash 冲突和组合后配置。"""
    previous, sources = _compose(policy, {})
    allowed = set(_rels(sources))
    entries: list[tuple[str, str]] = []
    originals: dict[str, str] = {}
    conflicts = []
    for item in files:
        rel = _rel(item.path)
        if rel not in allowed:
            raise ValueError('配置文件不在当前 workspace：configs/' + rel)
        if not isinstance(item.content, str):
            raise ValueError('文件内容必须是文本：configs/' + rel)
        disk = (CONFIG_DIR / rel).read_text()
        _editor_text(rel, disk)
        if _sha(disk) != item.hash:
            conflicts.append('configs/' + rel)
        try:
            data = source.parse(item.content)
        except Exception:
            raise ValueError(f'configs/{rel}: YAML 解析失败，请检查缩进和字段格式') from None
        if not isinstance(data, dict):
            raise ValueError(f'configs/{rel}: 根节点必须是映射')
        if redact(data) != data:
            raise ValueError(f'configs/{rel}: 请勿在配置中心写入凭据')
        entries.append((rel, item.content))
        originals[rel] = disk
    if conflicts:
        raise ConfigConflict(conflicts)
    config, _ = _compose(policy, dict(entries))
    for key in ('live', 'execute', 'confirm_execute'):
        if config['inference'].get(key) is not previous['inference'].get(key):
            raise ValueError('Protected field: inference.' + key)
    validate(config)
    return entries, originals, config


def commit_files(entries, originals, root: Path, backup_dir: Path | None = None) -> Path:
    """两阶段写入：全部临时文件就绪并备份后逐个替换；失败时清理临时文件并回滚已替换文件。"""
    staged: list[tuple[Path, str]] = []
    replaced: list[str] = []
    try:
        for rel, content in entries:
            staged.append((_stage(root, rel, content), rel))
        backup = _backup(entries) if backup_dir is None else backup_files(entries, root, backup_dir)
        for temp, rel in staged:
            os.replace(temp, root / rel)
            replaced.append(rel)
    except BaseException:
        for temp, _ in staged:
            _discard(temp)
        for rel in reversed(replaced):
            os.replace(_stage(root, rel, originals[rel]), root / rel)
        raise
    return backup


def save(policy: str, files) -> dict:
    if not files:
        raise ValueError('没有需要保存的文件')
    with SAVE_LOCK:
        entries, originals, config = _prepare(policy, files)
        backup = commit_files(entries, originals, CONFIG_DIR)
    return {
        'policy': policy,
        'config': config,
        'backup': str(backup),
        'files': [{'path': 'configs/' + rel, 'hash': _sha(content)} for rel, content in entries],
    }


def impact(file: str) -> dict:
    rel = _rel(file)
    _, usage, errors = _disk_index()
    used = usage.get(rel, [])
    return {'path': 'configs/' + rel, 'policies': used.copy(), 'shared': len(used) > 1,
            'policy_errors': errors.copy()}
