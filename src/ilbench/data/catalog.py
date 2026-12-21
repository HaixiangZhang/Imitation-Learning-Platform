"""只读扫描 LeRobot 数据集及预览元数据，不导入 FastAPI 或设备依赖。"""

import hashlib
import json
import os
from pathlib import Path

from ..paths import display_path

MAX_TREE_NODES = 120
MAX_TREE_DEPTH = 3
MAX_TASKS = 10
MAX_SCAN_DEPTH = 3


def read_metadata(path: Path) -> dict:
    try:
        data = json.loads(path.read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _tasks(root: Path) -> list[str]:
    path = root / 'meta' / 'tasks.jsonl'
    if not path.is_file():
        return []
    tasks: list[str] = []
    try:
        lines = path.read_text('utf-8', errors='replace').splitlines()
    except OSError:
        return tasks
    for line in lines[:MAX_TASKS]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get('task'):
            tasks.append(str(item['task']))
    return tasks


def _episode_count(root: Path) -> int | None:
    path = root / 'meta' / 'episodes.jsonl'
    if not path.is_file():
        return None
    try:
        lines = path.read_text('utf-8', errors='replace').splitlines()
    except OSError:
        return None
    return sum(1 for line in lines if line.strip())


def _tree(root: Path) -> tuple[list[dict], bool]:
    count = 0
    truncated = False

    def walk(folder: Path, depth: int) -> list[dict]:
        nonlocal count, truncated
        try:
            entries = sorted(folder.iterdir(), key=lambda item: (item.is_file(), item.name.lower()))
        except OSError:
            return []
        nodes: list[dict] = []
        for entry in entries:
            if entry.name.startswith('.'):
                continue
            if count >= MAX_TREE_NODES:
                truncated = True
                break
            count += 1
            if entry.is_dir():
                nodes.append({
                    'name': entry.name,
                    'type': 'dir',
                    'children': walk(entry, depth + 1) if depth < MAX_TREE_DEPTH else [],
                })
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = None
                nodes.append({'name': entry.name, 'type': 'file', 'size': size})
        return nodes

    return walk(root, 1), truncated


def preview(root: Path) -> dict:
    info_path = root / 'meta' / 'info.json'
    message = ''
    if info_path.is_file():
        info = read_metadata(info_path)
        if not info:
            message = 'meta/info.json 无法解析'
    else:
        info = {}
        message = '缺少 meta/info.json'

    episodes = _episode_count(root)
    total_episodes = info.get('total_episodes', episodes)
    stats = [
        {'label': 'episodes', 'value': str(total_episodes if total_episodes is not None else '—')},
        {'label': 'frames', 'value': str(info.get('total_frames', '—'))},
        {'label': 'fps', 'value': str(info.get('fps', '—'))},
        {'label': 'robot', 'value': str(info.get('robot_type', '—'))},
    ]
    features = [
        {
            'key': key,
            'dtype': str(spec.get('dtype', '')),
            'shape': ' × '.join(str(item) for item in spec.get('shape', [])),
        }
        for key, spec in (info.get('features') or {}).items()
        if isinstance(spec, dict)
    ]
    tree, truncated = _tree(root)
    return {
        'exists': True,
        'path': str(root),
        'name': root.name,
        'message': message,
        'stats': stats,
        'features': features,
        'tasks': _tasks(root),
        'tree': tree,
        'truncated': truncated,
    }


def delete_revision(root: Path, current: Path) -> str | None:
    """仅给项目数据目录内的真实数据集签发版本，目录替换或元数据更新后失效。"""
    if current == root or root.is_symlink() or current.resolve() != current.absolute():
        return None
    info = current / 'meta' / 'info.json'
    if info.is_symlink() or info.parent.is_symlink() or current.is_mount():
        return None
    try:
        stats = [path.stat() for path in (current, info)]
    except OSError:
        return None
    identity = [(s.st_dev, s.st_ino, s.st_ctime_ns) for s in stats]
    return hashlib.sha256(str(identity).encode()).hexdigest()


def scan(root: Path, project_root: Path) -> dict:
    if not root.is_dir():
        return {
            'root': display_path(root, project_root),
            'relative_root': display_path(root, project_root),
            'exists': False,
            'datasets': [],
        }

    datasets = []
    for dirpath, dirnames, _ in os.walk(root):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        dirnames[:] = sorted(
            name for name in dirnames if not name.startswith('.') and name != '__pycache__'
        )
        if depth > MAX_SCAN_DEPTH:
            dirnames[:] = []
            continue
        info_path = current / 'meta' / 'info.json'
        if not info_path.is_file():
            continue
        info = read_metadata(info_path)
        try:
            updated = info_path.stat().st_mtime
        except OSError:
            updated = None
        datasets.append({
            'name': current.name,
            'path': display_path(current, project_root),
            'episodes': info.get('total_episodes'),
            'frames': info.get('total_frames'),
            'fps': info.get('fps'),
            'robot_type': info.get('robot_type') or '',
            'updated': updated,
            'delete_revision': delete_revision(root, current),
        })
        dirnames[:] = []

    datasets.sort(key=lambda item: item['path'])
    return {
        'root': display_path(root, project_root),
        'relative_root': 'data',
        'exists': True,
        'datasets': datasets,
    }
