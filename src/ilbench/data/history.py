"""本机检查通过的训练数据集。检查作业与 Studio 跨进程共享。"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from .. import paths

logger = logging.getLogger(__name__)


def _signature(root: Path) -> str:
    """只读取目录项和文件属性，分片删除或修改后要求重新检查。"""
    if root.resolve() != root or not (root / 'meta/info.json').is_file():
        return ''
    digest = hashlib.sha256()
    for group in ('meta', 'data', 'videos'):
        folder = root / group
        if folder.is_symlink():
            return ''
        for file in sorted(folder.rglob('*')):
            if file.is_symlink():
                return ''
            if file.is_file():
                stat = file.stat()
                digest.update(repr((str(file.relative_to(root)), stat.st_size, stat.st_ctime_ns)).encode())
    return digest.hexdigest()


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    rows = json.loads(path.read_text('utf-8'))
    if not isinstance(rows, dict):
        raise ValueError('数据集检查日志格式错误')
    return rows


@contextmanager
def _update():
    folder = paths.VAR_DIR
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / 'dataset-history.json'
    with (folder / 'dataset-history.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = _read(log)
        yield rows
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / log.name
            staged.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
            staged.chmod(0o600)
            os.replace(staged, log)


def record(checks: dict[Path, bool], source: str, dataset=None) -> None:
    """按路径去重，同一版本的质量和完整性检查不能互相覆盖。"""
    if not checks:
        return
    try:
        with _update() as rows:
            for root, ok in checks.items():
                root = root.absolute()
                key = str(root)
                signature = _signature(root)
                if not signature:
                    rows.pop(key, None)
                    continue
                row = rows.get(key, {})
                if not isinstance(row, dict) or row.get('signature') != signature:
                    row = {'signature': signature}
                row.update({source: ok, 'checked_at': time.time_ns()})
                if dataset and ok:
                    row['settings'] = {k: dataset[k] for k in ('repo_id', 'train_fraction', 'val_fraction', 'split_file')}
                rows[key] = row
    except (OSError, ValueError, RuntimeError):
        logger.warning('无法保存数据集检查日志', exc_info=True)


def forget(path: str, revision: str) -> None:
    """只移除日志条目，绝不操作数据目录。"""
    key = str(paths.resolve_path(path))
    with _update() as rows:
        if key not in rows or str(rows[key]['checked_at']) != revision:
            raise ValueError('路径记录已更新，请刷新后重试')
        del rows[key]
        prefs = rows.get(_PREFS, {})
        if prefs.get('root') == path:
            for field in ('root', 'repo_id', 'split_file'):
                prefs.pop(field, None)


def entries() -> dict:
    rows = _read(paths.VAR_DIR / 'dataset-history.json')
    found = []
    for key, row in rows.items():
        if (not isinstance(row, dict) or not row.get('signature') or type(row.get('checked_at')) is not int
                or not (row.get('integrity') or row.get('quality'))
                or row.get('quality') is False or row.get('integrity') is False):
            continue
        root = Path(key)
        try:
            if not root.is_absolute() or _signature(root) != row['signature']:
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        display = root.relative_to(paths.PROJECT_ROOT) if root.is_relative_to(paths.PROJECT_ROOT) else root
        found.append((row['checked_at'], str(display), row.get('settings', {})))
    return {name: {'revision': str(stamp), 'settings': settings}
            for stamp, name, settings in sorted(found, reverse=True)}


def available() -> list[str]:
    return list(entries())


# Absolute dataset paths are the only valid dataset keys. Preferences never
# grant a dataset a passing signature or modify its check revision.
_PREFS = '@inference'


def inference_settings() -> dict:
    return _read(paths.VAR_DIR / 'dataset-history.json').get(_PREFS, {})


def save_inference(*, url=None, root='', policy='', checkpoint='', repo_id='', split_file='') -> dict:
    with _update() as rows:
        prefs = rows.setdefault(_PREFS, {})
        if url is not None:
            prefs['url'] = url
            if url:
                prefs['urls'] = [url, *(x for x in prefs.get('urls', []) if x != url)][:20]
        else:
            prefs.update(root=root, repo_id=repo_id, split_file=split_file)
            prefs.setdefault('checkpoints', {})[policy] = checkpoint
    return prefs
