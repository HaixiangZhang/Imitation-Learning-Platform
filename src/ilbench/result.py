"""统一任务结果产物：在 logging.output 下写 result.json。

五类任务（record/inspect/train/inference/evaluate）共用同一结构，字段可缺省，
写入使用临时文件 + os.replace，避免进程中断留下半份 JSON。
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
from pathlib import Path

from .config import snapshot
from .hub import local_path

SCHEMA_VERSION = 1
FILENAME = 'result.json'
ACTIONS = ('record', 'inspect', 'train', 'inference', 'evaluate')
STATUSES = ('success', 'failed')
KINDS = ('json', 'model', 'video', 'text')
ORDER = (
    'schema_version',
    'action',
    'status',
    'summary',
    'metrics',
    'artifacts',
    'quality',
    'dataset',
    'split',
    'config',
    'versions',
)


def versions() -> dict:
    """返回结果里记录的版本信息；包元数据按需读取，缺包不影响写结果。"""
    return {'python': platform.python_version(), 'ilbench': _package_version('ilbench')}


def _package_version(name: str) -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(name)
    except PackageNotFoundError:
        return 'unknown'


def artifact(name: str, path, kind: str = 'json') -> dict:
    if kind not in KINDS:
        raise ValueError(f'unknown artifact kind {kind!r}, expected one of {KINDS}')
    return {'name': name, 'path': str(path), 'kind': kind}


def quality_field(report: dict) -> dict:
    """把 quality.report 的明细压缩成结果摘要里的计数。"""
    episodes = report.get('episodes') or {}
    return {
        'ok': bool(report.get('ok')),
        'errors': len(report.get('errors') or []),
        'warnings': len(report.get('warnings') or []),
        'episodes': int(episodes.get('count') or 0),
        'fingerprint': report.get('fingerprint') or '',
    }


def dataset_field(c, fingerprint: str = '') -> dict:
    root = c.dataset.root if c.get('dataset') else None
    return {'root': str(local_path(root)) if root else '', 'fingerprint': fingerprint}


def config_field(c) -> dict:
    path = snapshot(c) / 'config.yaml'
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ''
    return {'path': str(path), 'hash': digest}


def payload(
    action: str,
    status: str,
    summary: str,
    *,
    metrics: dict | None = None,
    artifacts: list[dict] | None = None,
    quality: dict | None = None,
    dataset: dict | None = None,
    split: dict | None = None,
) -> dict:
    """组装结果内容；没有值的字段直接省略，字段名与共享契约保持一致。"""
    if action not in ACTIONS:
        raise ValueError(f'unknown action {action!r}, expected one of {ACTIONS}')
    if status not in STATUSES:
        raise ValueError(f'unknown status {status!r}, expected one of {STATUSES}')
    data = {'schema_version': SCHEMA_VERSION, 'action': action, 'status': status, 'summary': summary}
    if metrics is not None:
        data['metrics'] = metrics
    if artifacts:
        data['artifacts'] = artifacts
    if quality is not None:
        data['quality'] = quality
    if dataset is not None:
        data['dataset'] = dataset
    if split is not None:
        data['split'] = split
    return data


def write(c, data: dict) -> Path:
    """写入 snapshot(c) 下的 result.json，并补齐 config 与 versions。"""
    path = snapshot(c)
    body = {**data, 'config': config_field(c), 'versions': versions()}
    ordered = {key: body[key] for key in ORDER if key in body}
    ordered.update((key, value) for key, value in body.items() if key not in ORDER)
    target = path / FILENAME
    temporary = path / (FILENAME + '.tmp')
    temporary.write_text(json.dumps(ordered, ensure_ascii=False, indent=2))
    os.replace(temporary, target)
    return target


def failed(c, action: str, exc: BaseException) -> Path:
    """任务失败时也留下结构化结果，运行记录页无需解析日志即可看到原因。"""
    return write(c, payload(action, 'failed', f'{type(exc).__name__}: {exc}'))
