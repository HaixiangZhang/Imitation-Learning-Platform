import hashlib
import json
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException

from ..deps import dataset_lock, get_jobs

from ...data import history
from ...paths import CONFIG_DIR, JOBS_DIR, PROJECT_ROOT, resolve_path
from ..services.config_service import resolve
from ..services.dataset_integrity import inspect_datasets, quarantine, remove_empty
from .schemas import DatasetPreviewRequest
from .schemas_data import DatasetQualityResponse

router = APIRouter(tags=['data'])

DATA_DIR = PROJECT_ROOT / 'data'
MAX_TREE_NODES = 120
MAX_TREE_DEPTH = 3
MAX_TASKS = 10
MAX_SCAN_DEPTH = 3
QUALITY_FILES = ('quality.json', 'manifest.json', 'split.json')
MAX_JOB_REPORTS = 20


def _read_json(path: Path) -> dict:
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


def _preview(root: Path) -> dict:
    info_path = root / 'meta' / 'info.json'
    message = ''
    if info_path.is_file():
        info = _read_json(info_path)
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


def _display(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _delete_revision(root: Path, current: Path) -> str | None:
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


def _scan_datasets(root: Path) -> dict:
    if not root.is_dir():
        return {
            'root': _display(root),
            'relative_root': _display(root),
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
        info = _read_json(info_path)
        try:
            updated = info_path.stat().st_mtime
        except OSError:
            updated = None
        datasets.append({
            'name': current.name,
            'path': _display(current),
            'episodes': info.get('total_episodes'),
            'frames': info.get('total_frames'),
            'fps': info.get('fps'),
            'robot_type': info.get('robot_type') or '',
            'updated': updated,
            'delete_revision': _delete_revision(root, current),
        })
        dirnames[:] = []

    datasets.sort(key=lambda item: item['path'])
    return {
        'root': _display(root),
        'relative_root': 'data' if root == DATA_DIR else _display(root),
        'exists': True,
        'datasets': datasets,
    }


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def _weight_items() -> list[Path]:
    if not JOBS_DIR.is_dir():
        return []
    items: dict[Path, None] = {}
    for output in JOBS_DIR.glob('*/output'):
        for pattern in ('*.pt', '*.safetensors'):
            for path in output.glob(pattern):
                items[path] = None
        native = output / 'native'
        if native.is_dir():
            for child in native.iterdir():
                if child.is_dir() or child.suffix in {'.pt', '.safetensors'}:
                    items[child] = None
        pretrained = output / 'pretrained_model'
        if pretrained.is_dir():
            items[pretrained] = None
    return list(items)


@router.get('/dataset/scan')
def scan():
    return _scan_datasets(DATA_DIR)


def _integrity_roots() -> dict[str, Path]:
    if DATA_DIR.is_symlink():
        return {}
    roots = {entry['path']: PROJECT_ROOT / entry['path']
             for entry in _scan_datasets(DATA_DIR)['datasets']}
    recordings = DATA_DIR / 'recordings'
    if not recordings.is_symlink() and recordings.is_dir():
        for root in recordings.iterdir():
            if root.is_dir() and not root.name.startswith('.'):
                roots[_display(root)] = root
    return roots


@router.post('/dataset/integrity')
def dataset_integrity() -> dict:
    roots = _integrity_roots()
    report, _ = inspect_datasets(DATA_DIR, roots)
    history.record({roots[item['root']]: item['status'] == 'complete' for item in report['items']}, 'integrity')
    return report


@router.get('/dataset/available')
def available_datasets() -> dict:
    entries = history.entries()
    return {'paths': list(entries), 'entries': entries}


@router.post('/dataset/history/delete')
def forget_dataset(path: str = Body(...), revision: str = Body(...), confirm: bool = Body(False, strict=True)):
    if not confirm:
        raise ValueError('请确认移除路径记录')
    history.forget(path, revision)
    return {'ok': True}


@router.post('/dataset/cleanup')
def cleanup_datasets(revision: str = Body(...), confirm: bool = Body(False, strict=True),
                     jobs=Depends(get_jobs)) -> dict:
    if not confirm or not revision:
        raise ValueError('请先检查并确认清理范围')
    with dataset_lock:
        if jobs.list(status='running'):
            raise HTTPException(409, '请等待运行中的作业结束后再清理数据集')
        roots = _integrity_roots()
        report, candidates = inspect_datasets(DATA_DIR, roots)
        if revision != report['revision']:
            raise HTTPException(409, '清理范围已变化，请重新检查并确认')
        deleted, moved = [], {}
        try:
            for name, snapshot in candidates.items():
                if isinstance(snapshot, dict):
                    moved[name] = _display(quarantine(roots[name], DATA_DIR, snapshot))
                else:
                    remove_empty(roots[name], DATA_DIR, snapshot)
                    deleted.append(name)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, f'清理中止，已删除 {len(deleted)} 项，已隔离 {len(moved)} 项，请重新检查') from exc
        return {'deleted': deleted, 'quarantined': moved}


@router.post('/dataset/delete')
def delete_dataset(path: str = Body(...), revision: str = Body(...), confirm: bool = Body(False, strict=True),
                   jobs=Depends(get_jobs)):
    if not confirm or not revision:
        raise ValueError('请先确认删除已扫描的数据集')
    with dataset_lock:
        if jobs.list(status='running'):
            raise HTTPException(409, '请等待运行中的作业结束后再删除数据集')
        # 仅接受扫描结果中的精确路径，不能通过手动导入删除外部目录。
        entries = _scan_datasets(DATA_DIR)['datasets']
        item = next((entry for entry in entries if entry['path'] == path), None)
        if item is None or item['delete_revision'] != revision:
            raise HTTPException(409, '数据集不存在、已变化或不允许删除，请重新扫描')
        target = PROJECT_ROOT / path
        if (not target.is_relative_to(DATA_DIR) or target == DATA_DIR
                or _delete_revision(DATA_DIR, target) != revision):
            raise ValueError('只能删除 data 内已确认的数据集目录')
        try:
            shutil.rmtree(target)
        except OSError as exc:
            raise HTTPException(500, '未能完整删除数据集，请检查权限并重新扫描') from exc
        return {'ok': True, 'path': path}


@router.get('/artifacts')
def artifacts(policy: str = 'bc'):
    config = resolve(policy)[0]
    root = config.get('dataset', {}).get('root')
    dataset = {
        'path': str(root) if root else '',
        'exists': False,
        'episodes': None,
        'frames': None,
    }
    if root:
        path = resolve_path(root)
        dataset['exists'] = path.is_dir()
        if dataset['exists']:
            info = _read_json(path / 'meta' / 'info.json')
            dataset['episodes'] = info.get('total_episodes')
            dataset['frames'] = info.get('total_frames')

    weights = _weight_items()
    latest = max(weights, key=_mtime) if weights else None
    return {
        'dataset': dataset,
        'weights': {
            'path': _display(JOBS_DIR),
            'exists': JOBS_DIR.is_dir(),
            'count': len(weights),
            'latest': _display(latest) if latest is not None else None,
        },
        'jobs': {
            'path': _display(JOBS_DIR),
            'count': sum(1 for _ in JOBS_DIR.glob('*/job.json')) if JOBS_DIR.is_dir() else 0,
        },
        'configs': {
            'path': _display(CONFIG_DIR),
            'files': len(list(CONFIG_DIR.rglob('*.yaml'))) if CONFIG_DIR.is_dir() else 0,
        },
    }


def _read_report(path: Path) -> tuple[dict | None, str | None]:
    """读取 JSON 对象：缺失返回 (None, None)，内容异常返回 (None, 说明)。"""
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text('utf-8'))
    except (OSError, ValueError) as exc:
        return None, f'{path.name} 无法解析：{exc}'
    if not isinstance(data, dict):
        return None, f'{path.name} 不是 JSON 对象'
    return data, None


def _quality_root(raw: str | None, policy: str) -> Path | None:
    """与 /dataset/preview 一致：相对路径按项目根解析，缺省回落到 dataset.root。"""
    if raw is not None:
        value = raw.strip()
        if not value:
            raise ValueError('数据集路径不能为空')
        if '\x00' in value:
            raise ValueError('数据集路径包含非法字符')
        path = Path(value).expanduser()
        if not path.is_absolute():
            if not (PROJECT_ROOT / path).resolve().is_relative_to(PROJECT_ROOT):
                raise ValueError(f'数据集路径不能超出项目目录：{value}')
        return resolve_path(value)
    root = resolve(policy)[0].get('dataset', {}).get('root')
    return resolve_path(root) if root else None


def _output_dir(policy: str) -> Path | None:
    output = resolve(policy)[0].get('logging', {}).get('output')
    return resolve_path(output) if output else None


def _job_report(root: Path) -> Path | None:
    """最近一次 inspect 任务的输出中，质量报告 root 与当前数据集一致的目录。"""
    if not JOBS_DIR.is_dir():
        return None
    folders = sorted(
        (item for item in JOBS_DIR.glob('*/output') if item.is_dir()),
        key=_mtime,
        reverse=True,
    )[:MAX_JOB_REPORTS]
    for folder in folders:
        data, _ = _read_report(folder / 'quality.json')
        owner = (data or {}).get('root')
        if owner and Path(str(owner)).resolve() == root.resolve():
            return folder
    return None


def _report_dir(root: Path, policy: str, warnings: list[str]) -> Path | None:
    """按 path 本身、logging.output、最近任务输出的顺序定位质量报告。"""
    if any((root / name).is_file() for name in QUALITY_FILES):
        return root

    output = _output_dir(policy)
    if (
        output is not None
        and output != root
        and any((output / name).is_file() for name in QUALITY_FILES)
    ):
        data, _ = _read_report(output / 'quality.json')
        owner = (data or {}).get('root')
        if data is not None and owner and Path(str(owner)).resolve() != root.resolve():
            warnings.append(f'{_display(output)} 中的质量报告属于其他数据集：{owner}')
        else:
            return output

    return _job_report(root)


@router.get('/dataset/quality', response_model=DatasetQualityResponse)
def dataset_quality(path: str | None = None, policy: str = 'bc'):
    root = _quality_root(path, policy)
    if root is None:
        return {
            'exists': False,
            'path': '',
            'message': '未配置数据集路径',
            'warnings': ['未配置 dataset.root，也没有传入 path 参数'],
        }
    if not root.is_dir():
        return {'exists': False, 'path': str(root), 'message': '路径不存在或不是目录'}

    warnings: list[str] = []
    folder = _report_dir(root, policy, warnings)
    quality = manifest = split = None

    if folder is None:
        warnings.append(f'缺少 quality.json，请先运行数据集检查（inspect）生成质量报告：{root}')
    else:
        quality, error = _read_report(folder / 'quality.json')
        if error:
            warnings.append(error)
        elif quality is None:
            warnings.append(f'缺少 quality.json，请先运行数据集检查（inspect）：{folder / "quality.json"}')

        manifest, error = _read_report(folder / 'manifest.json')
        if error:
            warnings.append(error)
        elif manifest is None:
            warnings.append(f'缺少 manifest.json：{folder / "manifest.json"}')

        split, error = _read_report(folder / 'split.json')
        if split is None and isinstance(manifest, dict) and isinstance(manifest.get('split'), dict):
            split, error = manifest['split'], None
        if error:
            warnings.append(error)
        elif split is None:
            warnings.append(f'缺少 split.json：{folder / "split.json"}')

    return {
        'path': str(root),
        'exists': True,
        'source': str(folder) if folder is not None else None,
        'message': '',
        'quality': quality,
        'manifest': manifest,
        'split': split,
        'warnings': warnings,
    }


@router.post('/dataset/preview')
def preview(body: DatasetPreviewRequest):
    root = body.root
    if root is None:
        root = resolve(body.policy)[0].get('dataset', {}).get('root')
    if not root:
        return {'exists': False, 'path': '', 'message': '未配置数据集路径'}

    path = resolve_path(root)
    if not path.is_dir():
        return {'exists': False, 'path': str(path), 'message': '路径不存在或不是目录'}

    return _preview(path)
