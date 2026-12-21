"""Keep model checkpoints independent from job logs and their retention."""
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from ..paths import display_path, resolve_path

MANIFEST = 'training-output.json'


def new_model_directory(config, log_dir: Path) -> Path:
    """Record the destination without creating it: LeRobot requires a fresh path."""
    policy = config.policy.name
    if not re.fullmatch(r'[A-Za-z0-9_-]+', policy):
        raise ValueError('非法的训练策略名称')
    if not isinstance(config.logging.train_root, str) or not config.logging.train_root.strip():
        raise ValueError('请配置 logging.train_root')
    root = resolve_path(config.logging.train_root)
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError('训练输出根目录不能包含符号链接')
    root.mkdir(parents=True, exist_ok=True)
    path = root / f'{policy}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:12]}'
    with TemporaryDirectory(dir=log_dir) as tmp:
        staged = Path(tmp) / MANIFEST
        staged.write_text(json.dumps({'path': display_path(path)}, ensure_ascii=False), encoding='utf-8')
        staged.replace(log_dir / MANIFEST)
    return path


def model_directory(log_dir: Path) -> Path | None:
    manifest = log_dir / MANIFEST
    if not manifest.exists():
        return None
    return resolve_path(json.loads(manifest.read_text(encoding='utf-8'))['path'])


def saved_weights(model):
    """Newest usable inference path first. Never report optimizer or scheduler files."""
    checkpoints = model / 'checkpoints'
    if not checkpoints.is_dir() or checkpoints.is_symlink():
        return
    for step in sorted(checkpoints.iterdir(), key=lambda p: int(p.name) if p.name.isdecimal() else -1,
                       reverse=True):
        if step.name.startswith('.') or step.is_symlink() or not step.is_dir():
            continue
        weight = step / 'bc.pt'
        native = step / 'pretrained_model'
        if not weight.is_symlink() and weight.is_file():
            yield weight
        elif not native.is_symlink() and (native / 'config.json').is_file():
            yield native
