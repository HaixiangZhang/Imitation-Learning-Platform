"""离线数据集的路径、版本检查和发布。调用方持有 dataset_lock。"""

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

from ...data.merge import merge_pair, validate_pair
from ...paths import display_path
from .dataset_integrity import inspect_datasets


class DatasetConflict(ValueError):
    """预检后任一输入或输出发生变化。"""


def local_path(project: Path, value: str) -> Path:
    if not value or '\x00' in value or '..' in Path(value).parts or '://' in value:
        raise ValueError('请填写有效本地路径，不允许使用 .. 或远程地址')
    try:
        path = project / Path(value).expanduser()
    except RuntimeError as exc:
        raise ValueError('无法解析用户主目录，请使用绝对路径') from exc
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('数据集路径不允许包含符号链接')
    return path


def _output_parent(data: Path, target: Path) -> Path:
    if not target.is_relative_to(data) or target in (data, data / 'recordings'):
        raise ValueError('输出路径须为项目 data 目录中的新数据集')
    if any(part.startswith('.') for part in target.relative_to(data).parts):
        raise ValueError('输出目录不可隐藏')
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    for parent in target.parents:
        if parent.is_symlink() or (parent / 'meta/info.json').exists():
            raise ValueError('输出目录不能位于已有数据集或符号链接中')
        if parent == data:
            break
    base = next(p for p in target.parents if p.exists())
    if not base.is_dir() or not os.access(base, os.W_OK | os.X_OK):
        raise ValueError('输出目录的父路径不可写')
    return base


def snapshot(sources: tuple[Path, ...], target: Path) -> tuple[str, int]:
    digest = hashlib.sha256(os.fsencode(target))
    size = 0

    def fail(error):
        raise error

    for root in sources:
        if not (root / 'meta/info.json').is_file():
            raise ValueError(f'缺少数据集元数据：{root}/meta/info.json')
        for folder, dirs, files in os.walk(root, onerror=fail):
            dirs.sort()
            for name in ['', *sorted(files)]:
                path = Path(folder) / name
                st = path.lstat()
                if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    raise ValueError('源数据集不能包含符号链接或特殊文件')
                if path != root / 'meta/info.json' and path.parts[-2:] == ('meta', 'info.json'):
                    raise ValueError('源目录中包含嵌套数据集')
                if stat.S_ISREG(st.st_mode):
                    size += st.st_size
                digest.update(repr((str(path), st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns)).encode())
            if any((Path(folder) / name).is_symlink() for name in dirs):
                raise ValueError('源数据集不能包含符号链接')
    return digest.hexdigest(), size


def check_output(data: Path, target: Path, size: int) -> None:
    parent = _output_parent(data, target)
    if shutil.disk_usage(parent).free < size:
        raise ValueError(f'磁盘空间不足，预计需要 {size:,} 字节')


def _verify(data: Path, roots: dict[str, Path]) -> None:
    report, _ = inspect_datasets(data, roots)
    for item in report['items']:
        if item['status'] != 'complete':
            raise ValueError(f"{item['root']}未通过完整性检查：{'，'.join(item['reasons'])}")


def _publish(source: Path, target: Path) -> None:
    # POSIX rename 会覆盖并发创建的空目录，Linux 使用 RENAME_NOREPLACE。
    if os.name == 'nt':
        source.rename(target)
        return
    import ctypes

    rename = getattr(ctypes.CDLL(None, use_errno=True), 'renameat2', None)
    if rename is None:
        raise ValueError('系统不支持无覆盖的原子目录重命名')
    at_fdcwd, noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(source), at_fdcwd, os.fsencode(target), noreplace):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def prepare_merge(project: Path, data: Path, first: str, second: str, output: str,
                  revision: str | None = None) -> dict:
    """未提供 revision 时仅检查。提供版本时重新验证并原子发布。"""
    a, b = local_path(project, first), local_path(project, second)
    if not a.is_dir() or not b.is_dir():
        raise ValueError('两个源路径均须为已有数据集目录')
    if a.samefile(b) or a.is_relative_to(b) or b.is_relative_to(a):
        raise ValueError('请选择两个不同且不互相嵌套的数据集')
    target = local_path(data / 'recordings' if Path(output).name == output else project, output)
    if target.is_relative_to(a) or target.is_relative_to(b):
        raise ValueError('输出目录不能位于源数据集内')
    version, size = snapshot((a, b), target)
    if revision is not None and revision != version:
        raise DatasetConflict('数据集或输出路径已变化，请重新检查')
    check_output(data, target, size)
    summary = validate_pair(a, b)
    _verify(data, {'数据集 A': a, '数据集 B': b})
    report = dict(first=display_path(a, project), second=display_path(b, project),
                  output=display_path(target, project), revision=version, **summary)
    if revision is not None:
        save_dataset(data, (a, b), target, version, summary, lambda dest: merge_pair(a, b, dest))
    return report


def save_dataset(data: Path, sources: tuple[Path, ...], target: Path, version: str,
                 summary: dict, write: Callable[[Path], None]) -> None:
    """在同一文件系统写入、验证，源目录仍匹配快照时才发布。"""
    _output_parent(data, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _output_parent(data, target)
    with tempfile.TemporaryDirectory(prefix='.merge-', dir=target.parent) as tmp:
        destination = Path(tmp) / 'dataset'
        destination.mkdir()
        write(destination)
        _verify(data, {'输出数据集': destination})
        info = json.loads((destination / 'meta/info.json').read_text('utf-8'))
        for key, field in [('episodes', 'total_episodes'), ('frames', 'total_frames'), ('fps', 'fps')]:
            if info.get(field) != summary[key]:
                raise ValueError('输出结果与预检数量或帧率不符，已取消保存')
        if snapshot(sources, target)[0] != version:
            raise DatasetConflict('处理期间源数据集发生变化，请重新检查')
        _output_parent(data, target)
        _publish(destination, target)
