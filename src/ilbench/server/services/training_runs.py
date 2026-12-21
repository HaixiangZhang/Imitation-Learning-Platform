"""Combine Studio jobs with model runs retained independently of job history."""
import json
import logging
import re
from pathlib import Path

from ..jobs.logs import tail, training_log_metrics
from ...paths import resolve_path
from ...policies.training_output import MANIFEST, model_directory


def model_folders(root: Path) -> list[Path]:
    """Only the immediate model directories containing a real checkpoints directory."""
    if any(p.is_symlink() for p in (root, *root.parents)) or not root.is_dir():
        return []
    models = []
    for model in root.iterdir():
        if model.name.startswith('.') or model.is_symlink() or not model.is_dir():
            continue
        checkpoints = model / 'checkpoints'
        if not checkpoints.is_symlink() and checkpoints.is_dir():
            models.append(model)
    return models


def _job_model(job: dict) -> Path | None:
    try:
        output = resolve_path(job['output'])
        manifest = output / MANIFEST
        if any(p.is_symlink() for p in (manifest, *manifest.parents)) or not manifest.is_file():
            return None
        return model_directory(output)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        # Keep old jobs selectable even with an invalid or interrupted manifest.
        return None


def retain_native_metrics(root: Path, job: dict, console: Path) -> None:
    """原生训练不写作业指标。只存控制台已识别的数值，不能覆盖原生输出。"""
    model = _job_model(job)
    if model is None or model.parent != root or model.name.startswith('.'):
        return
    try:
        if any(p.is_symlink() for p in (model, *model.parents)) or not model.is_dir():
            return
        if console.is_symlink():
            return
        rows = training_log_metrics(tail(console))
        if rows:
            with (model / 'metrics.jsonl').open('x', encoding='utf-8') as file:
                for row in rows:
                    file.write(json.dumps(row) + '\n')
    except FileExistsError:
        pass  # 原生后端已写入文件，保留原始精度。
    except OSError:
        logging.getLogger(__name__).warning('无法保存训练指标，仍可通过作业日志查看', exc_info=True)


def training_runs(root: Path, jobs: list[dict]) -> list[dict]:
    folders = set(model_folders(root))
    options = []
    for job in jobs:
        model = _job_model(job)
        folder = None
        if model is not None and model in folders:
            folder = model.name
            folders.remove(model)
        options.append((job['created'], {
            'id': job['id'], 'job_id': job['id'], 'folder': folder,
            'policy': job.get('policy') or '', 'status': job['status'],
        }))

    for model in folders:
        try:
            modified = model.stat().st_mtime
        except OSError:
            continue
        # Only infer policy for the exact naming scheme used by new_model_directory.
        generated = re.fullmatch(r'([A-Za-z0-9_-]+)_\d{8}_\d{6}_[a-f0-9]{12}', model.name)
        options.append((modified, {
            'id': 'folder:' + model.name, 'job_id': None, 'folder': model.name,
            'policy': generated[1] if generated else '', 'status': 'folder',
        }))
    return [item for _, item in sorted(options, key=lambda pair: (pair[0], pair[1]['id']), reverse=True)]
