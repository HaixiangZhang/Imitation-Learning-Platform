"""Offline checks for local LeRobot v3 recordings. Never load from the Hub."""

import hashlib
import json
import os
import uuid
from collections import Counter
from contextlib import ExitStack
from pathlib import Path


def _file(root: Path, name: str) -> bool:
    path = root / name
    if not path.is_relative_to(root) or path.resolve() != path.absolute():
        raise ValueError('非法路径或符号链接')
    return path.is_file() and path.stat().st_size > 0


def _shard(row: dict, prefix: str, suffix: str) -> str:
    chunk = row[f'{prefix}/chunk_index']
    index = row[f'{prefix}/file_index']
    return f'{prefix}/chunk-{chunk:03d}/file-{index:03d}.{suffix}'


def _check_v3(root: Path, info: dict) -> list[str]:
    if not _file(root, 'meta/tasks.parquet'):
        return ['缺少任务元数据 meta/tasks.parquet 或文件为空']
    episodes = sorted(root.glob('meta/episodes/chunk-*/file-*.parquet'))
    data = sorted(root.glob('data/chunk-*/file-*.parquet'))
    if not episodes or not data:
        return ['缺少 episode 索引或帧数据分片']

    import pyarrow.parquet as pq

    tasks = pq.read_metadata(root / 'meta/tasks.parquet').num_rows
    if tasks < 1 or tasks != info.get('total_tasks', tasks):
        return ['任务数量与元数据不符']
    features = info['features']
    videos = [key for key, spec in features.items() if spec['dtype'] == 'video']
    expected = Counter()
    video_frames = Counter()
    columns = ['episode_index', 'length', 'data/chunk_index', 'data/file_index']
    for key in videos:
        columns.extend([f'videos/{key}/chunk_index', f'videos/{key}/file_index'])
    for part in episodes:
        if not _file(root, str(part.relative_to(root))):
            return ['episode 索引为空']
        for row in pq.ParquetFile(part).read(columns=columns).to_pylist():
            index, length = row['episode_index'], row['length']
            if index != len(expected) or length <= 0:
                return ['episode 索引不连续或长度无效']
            expected[_shard(row, 'data', 'parquet'), index] = length
            for key in videos:
                video = _shard(row, f'videos/{key}', 'mp4')
                video_frames[video] += length
                if not _file(root, video):
                    return [f'episode {index} 缺少视频或文件为空：{video}']
    if len(expected) != info['total_episodes'] or sum(expected.values()) != info['total_frames']:
        return ['episode 数量或累计帧数与 meta/info.json 不符']
    for video, frames in video_frames.items():
        import av

        try:
            with (root / video).open('rb') as handle, av.open(handle, format='mov') as container:
                track = container.streams.video[0]
                if track.frames and track.frames != frames:
                    return [f'视频帧数与 episode 索引不符：{video}']
                if next(container.decode(track), None) is None:
                    return [f'视频没有可解码的帧：{video}']
        except (av.error.InvalidDataError, EOFError, IndexError):
            return [f'视频容器损坏或缺少视频流：{video}']
    actual = Counter()
    for part in data:
        name = str(part.relative_to(root))
        if not _file(root, name):
            return [f'帧数据文件为空：{name}']
        parquet = pq.ParquetFile(part)
        missing = set(features).difference(videos, parquet.schema_arrow.names)
        if missing:
            return [f'{name} 缺少字段：{", ".join(sorted(missing))}']
        for batch in parquet.iter_batches(columns=['episode_index']):
            actual.update((name, index) for index in batch.column(0).to_pylist())
    return [] if actual == expected else ['逐集帧数或所属数据分片与 episode 索引不符']


def _identity(stat: os.stat_result) -> tuple:
    return stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_size


def _empty_snapshot(root: Path, data: Path) -> list | None:
    # Only an untouched LeRobot skeleton qualifies. Even hidden files veto cleanup.
    meta = root / 'meta'
    info = meta / 'info.json'
    if (root.parent != data / 'recordings' or root.resolve() != root.absolute()
            or root.is_mount() or meta.is_mount() or meta.is_symlink() or info.is_symlink()
            or list(root.iterdir()) != [meta] or list(meta.iterdir()) != [info]
            or not info.is_file() or info.stat().st_nlink != 1):
        return None
    return [_identity(p.stat()) for p in (data, root.parent, root, meta, info)]


def _inspect(root: Path, data: Path) -> tuple:
    if root.resolve() != root.absolute() or not _file(root, 'meta/info.json'):
        return 'unknown', ['缺少有效 meta/info.json 或目录包含链接'], None
    before = _identity((root / 'meta/info.json').stat())
    info = json.loads((root / 'meta/info.json').read_text('utf-8'))
    counts = info['total_episodes'], info['total_frames']
    if any(type(n) is not int or n < 0 for n in counts):
        return 'unknown', ['episode 数或帧数无效'], None
    features = info.get('features')
    if (info.get('codebase_version') != 'v3.0' or not isinstance(features, dict) or not features
            or not all(isinstance(v, dict) and v.get('dtype') for v in features.values())
            or type(info.get('fps')) not in (int, float) or not info['fps'] > 0):
        return 'unknown', ['未识别的 LeRobot 版本或缺少特征定义'], None
    if 0 in counts:
        snapshot = _empty_snapshot(root, data) if counts == (0, 0) else None
        if snapshot and snapshot[-1] != before:
            raise ValueError('检查期间元数据发生变化')
        return 'incomplete', ['没有已完成的 episode 或帧'], snapshot
    reasons = _check_v3(root, info)
    return 'incomplete' if reasons else 'complete', reasons, None


def _quarantine_snapshot(root: Path, data: Path) -> dict | None:
    """Keep recoverable shards intact. Skip foreign, hidden, nested and linked content."""
    if root.parent != data / 'recordings' or root.resolve() != root.absolute() or root.is_mount():
        return None
    digest = hashlib.sha256()
    def fail(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=fail):
        dirs.sort()
        for name in dirs + sorted(files):
            path = Path(folder) / name
            relative = path.relative_to(root)
            if (name.startswith('.') or path.is_symlink() or path.is_mount()
                    or relative.parts[0] not in ('meta', 'data', 'videos', 'images')
                    or (name == 'info.json' and str(relative) != 'meta/info.json')):
                return None
            if name in files and (not path.is_file() or path.suffix not in ('.json', '.mp4', '.parquet', '.png', '.jpg')):
                return None
            digest.update(repr((str(relative), _identity(path.stat()))).encode())
    return {'identity': _identity(root.stat()), 'tree': digest.hexdigest()}


def quarantine(root: Path, data: Path, snapshot: dict) -> Path:
    if _quarantine_snapshot(root, data) != snapshot:
        raise ValueError('数据集已变化，请重新检查')
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    with ExitStack() as stack:
        def open_dir(name, parent=None):
            fd = os.open(name, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        recordings = open_dir('recordings', open_dir(data))
        try:
            os.mkdir('.incomplete', mode=0o700, dir_fd=recordings)
        except FileExistsError:
            pass
        archive = open_dir('.incomplete', recordings)
        batch = uuid.uuid4().hex
        os.mkdir(batch, mode=0o700, dir_fd=archive)
        target = open_dir(batch, archive)
        if _identity(os.stat(root.name, dir_fd=recordings, follow_symlinks=False)) != snapshot['identity']:
            raise ValueError('目录已更换，请重新检查')
        os.rename(root.name, root.name, src_dir_fd=recordings, dst_dir_fd=target)
    return root.parent / '.incomplete' / batch / root.name


def inspect_datasets(data: Path, roots: dict[str, Path]) -> tuple[dict, dict]:
    items, candidates = [], {}
    for name, root in sorted(roots.items()):
        try:
            status, reasons, snapshot = _inspect(root, data)
            if status == 'incomplete' and snapshot is None:
                snapshot = _quarantine_snapshot(root, data)
        except ImportError:
            status, reasons, snapshot = 'unknown', ['缺少 pyarrow 或 PyAV，无法验证分片及视频'], None
        except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, AttributeError, OverflowError):
            status, reasons, snapshot = 'unknown', ['元数据或分片无法读取，请手动检查'], None
        items.append(dict(root=name, status=status, reasons=reasons, cleanable=bool(snapshot),
                          operation='quarantine' if isinstance(snapshot, dict) else 'delete' if snapshot else None))
        if snapshot:
            candidates[name] = snapshot
    revision = hashlib.sha256(json.dumps(candidates, sort_keys=True).encode()).hexdigest()
    return {'items': items, 'revision': revision}, candidates


def remove_empty(root: Path, data: Path, snapshot: list) -> None:
    """Pin checked directories and unlink only the known file, never recurse."""
    if root.parent != data / 'recordings':
        raise ValueError('清理路径不在采集目录内')
    with ExitStack() as stack:
        parent = None
        for level, name in enumerate((data, 'recordings', root.name, 'meta')):
            fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
            stack.callback(os.close, fd)
            stat = _identity(os.fstat(fd))
            # Earlier removals in this batch change the parent directory ctime.
            if stat[:2] != snapshot[level][:2] or (level >= 2 and stat != snapshot[level]):
                raise ValueError('目录已变化，请重新检查')
            if level == 1:
                recordings = fd
            elif level == 2:
                dataset = fd
            parent = fd
        if (os.listdir(dataset) != ['meta'] or os.listdir(fd) != ['info.json']
                or _identity(os.stat('info.json', dir_fd=fd, follow_symlinks=False)) != snapshot[-1]):
            raise ValueError('数据集内容已变化，请重新检查')
        os.unlink('info.json', dir_fd=fd)
        os.rmdir('meta', dir_fd=dataset)
        os.rmdir(root.name, dir_fd=recordings)
