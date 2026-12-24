import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from fastapi import APIRouter, Body, Depends, HTTPException

from ..deps import dataset_lock, get_jobs

from ...data import catalog, history
from ...metrics import read_metrics
from ...policies.training_output import saved_weights
from ...paths import CONFIG_DIR, JOBS_DIR, PROJECT_ROOT, display_path, resolve_path
from ..services.config_service import resolve
from ..services.training_runs import model_folders, training_runs
from ..services.dataset_integrity import inspect_datasets, quarantine, remove_empty
from ..services.dataset_merge import DatasetConflict, prepare_merge
from ..services.dataset_edit import prepare_edit
from .schemas import DatasetPreviewRequest
from .schemas_data import DatasetQualityResponse

router = APIRouter(tags=['data'])

DATA_DIR = PROJECT_ROOT / 'data'
QUALITY_FILES = ('quality.json', 'manifest.json', 'split.json')
MAX_JOB_REPORTS = 20


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def _weight_items(root: Path) -> list[Path]:
    return [weight for model in model_folders(root) for weight in saved_weights(model)]


def _train_root() -> Path:
    return resolve_path(resolve('bc')[0]['logging']['train_root'])


@router.get('/training-runs')
def list_training_runs(jobs=Depends(get_jobs)) -> list[dict]:
    return training_runs(_train_root(), jobs.list(action='train'))


@router.get('/training-runs/metrics')
def training_metrics(folder: str) -> dict:
    # Match a directory from the scan, never join the supplied value to the root.
    model = next((path for path in model_folders(_train_root()) if path.name == folder), None)
    if model is None:
        raise HTTPException(404, '训练目录不存在或不可用，请重新扫描')
    return {'metrics': read_metrics(model)}


@router.get('/dataset/scan')
def scan():
    return catalog.scan(DATA_DIR, PROJECT_ROOT)


class MergePaths(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True, str_max_length=4096)
    first: str
    second: str
    output: str


class MergeRequest(MergePaths):
    revision: str
    confirm: bool = False


@contextmanager
def _dataset_guard(jobs):
    with dataset_lock:
        if jobs.list(status='running'):
            raise HTTPException(409, '请等待运行中的作业结束后再处理数据集')
        try:
            yield
        except DatasetConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(409, '输出目录已存在，请选择新路径') from exc
        except OSError as exc:
            raise ValueError('无法读写数据集，请检查路径、权限及磁盘空间') from exc


@router.post('/dataset/merge/check')
def check_dataset_merge(body: MergePaths, jobs=Depends(get_jobs)) -> dict:
    with _dataset_guard(jobs):
        return prepare_merge(PROJECT_ROOT, DATA_DIR, body.first, body.second, body.output)


@router.post('/dataset/merge')
def merge_datasets(body: MergeRequest, jobs=Depends(get_jobs)) -> dict:
    if not body.confirm or not body.revision:
        raise ValueError('请先检查并确认合并数据集')
    with _dataset_guard(jobs):
        return prepare_merge(PROJECT_ROOT, DATA_DIR, body.first, body.second, body.output, body.revision)


class EditPaths(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True, str_max_length=4096)
    source: str
    operation: Literal['repair', 'delete']
    episode: int | None = None
    output: str = ''


class EditRequest(EditPaths):
    revision: str
    confirm: bool = False


@router.post('/dataset/edit/check')
def check_dataset_edit(body: EditPaths, jobs=Depends(get_jobs)) -> dict:
    with _dataset_guard(jobs):
        return prepare_edit(PROJECT_ROOT, DATA_DIR, **body.model_dump())


@router.post('/dataset/edit')
def edit_dataset(body: EditRequest, jobs=Depends(get_jobs)) -> dict:
    if not body.confirm or not body.revision:
        raise ValueError('请先检查并确认操作')
    with _dataset_guard(jobs):
        return prepare_edit(PROJECT_ROOT, DATA_DIR, **body.model_dump(exclude={'confirm'}))


def _integrity_roots() -> dict[str, Path]:
    if DATA_DIR.is_symlink():
        return {}
    roots = {entry['path']: PROJECT_ROOT / entry['path']
             for entry in catalog.scan(DATA_DIR, PROJECT_ROOT)['datasets']}
    recordings = DATA_DIR / 'recordings'
    if not recordings.is_symlink() and recordings.is_dir():
        for root in recordings.iterdir():
            if root.is_dir() and not root.name.startswith('.'):
                roots[display_path(root, PROJECT_ROOT)] = root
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
    return {'paths': list(entries), 'entries': entries, 'inference': history.inference_settings()}


class LocalPaths(BaseModel):
    model_config = ConfigDict(extra='forbid', str_max_length=4096, str_strip_whitespace=True)
    root: str
    policy: str
    checkpoint: str
    repo_id: str = ''
    split_file: str = ''


class RemoteAddress(BaseModel):
    model_config = ConfigDict(extra='forbid', str_max_length=2048, str_strip_whitespace=True)
    url: str


@router.post('/dataset/inference')
def save_inference(body: LocalPaths | RemoteAddress):
    if isinstance(body, RemoteAddress):
        if body.url:
            address = urlsplit(body.url)
            if (address.scheme not in ('http', 'https') or not address.hostname
                    or address.username is not None or address.query or address.fragment
                    or address.port == 0 or any(ch.isspace() for ch in body.url)):
                raise ValueError('仅保存不含凭据、查询参数或片段的 HTTP(S) 地址')
    elif body.policy not in {p.stem for p in (CONFIG_DIR / 'policy').glob('*.yaml')}:
        raise ValueError('请选择已有策略')
    return history.save_inference(**body.model_dump())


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
                    moved[name] = display_path(quarantine(roots[name], DATA_DIR, snapshot), PROJECT_ROOT)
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
        entries = catalog.scan(DATA_DIR, PROJECT_ROOT)['datasets']
        item = next((entry for entry in entries if entry['path'] == path), None)
        if item is None or item['delete_revision'] != revision:
            raise HTTPException(409, '数据集不存在、已变化或不允许删除，请重新扫描')
        target = PROJECT_ROOT / path
        if (not target.is_relative_to(DATA_DIR) or target == DATA_DIR
                or catalog.delete_revision(DATA_DIR, target) != revision):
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
            info = catalog.read_metadata(path / 'meta' / 'info.json')
            dataset['episodes'] = info.get('total_episodes')
            dataset['frames'] = info.get('total_frames')

    train_root = resolve_path(config['logging']['train_root'])
    weights = _weight_items(train_root)
    latest = max(weights, key=_mtime) if weights else None
    return {
        'dataset': dataset,
        'weights': {
            'path': display_path(train_root),
            'exists': train_root.is_dir(),
            'count': len(weights),
            'latest': display_path(latest) if latest is not None else None,
        },
        'jobs': {
            'path': display_path(JOBS_DIR),
            'count': sum(1 for _ in JOBS_DIR.glob('*/job.json')) if JOBS_DIR.is_dir() else 0,
        },
        'configs': {
            'path': display_path(CONFIG_DIR),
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
            warnings.append(f'{display_path(output)} 中的质量报告属于其他数据集：{owner}')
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
        if isinstance(manifest, dict) and 'split' in manifest:
            current = manifest['split']
            if not isinstance(current, dict) or (split is not None and current != split):
                split, error = None, '本次检查未生成有效划分或与 split.json 不一致，请重新检查'
            elif split is None:
                split, error = current, None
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

    return catalog.preview(path)
