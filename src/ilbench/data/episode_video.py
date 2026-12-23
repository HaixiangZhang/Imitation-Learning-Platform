"""本地 v3 视频检修。只裁剪有明确边界的尾段，始终另存。"""

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import shutil

import numpy as np

from .merge import _check_indices, _info, _stats, _tasks


def _packets(container, fps):
    if len(container.streams) != 1 or len(container.streams.video) != 1:
        raise ValueError('仅支持单视频流分片')
    index = 0
    for packet in container.demux(video=0):
        if not packet.size:
            continue
        if (
            packet.pts is None
            or packet.pts != packet.dts
            or abs(packet.pts * packet.time_base * fps - index) > 0.05
        ):
            raise ValueError('视频时间戳不连续或存在重排帧，无法安全无损裁剪')
        yield index, packet
        index += 1


def _hashes(path, fps):
    import av

    with av.open(str(path), format='mov') as container:
        container.streams.video[0].thread_type = 'AUTO'
        for i, frame in enumerate(container.decode(video=0)):
            if frame.time is None or abs(frame.time * fps - i) > 0.05:
                raise ValueError('解码后视频帧时间不连续')
            yield sha256(frame.to_ndarray()).digest()


def trim_video(source: Path, destination: Path, fps: int, cuts: list[tuple[int, int]]) -> None:
    """去掉有序、不相交的半开帧区间，复核每一帧解码像素。"""
    import av

    if destination.exists():
        raise ValueError('目标视频已存在')
    if not cuts:
        shutil.copyfile(source, destination)
        return
    end = 0
    for start, stop in cuts:
        if start < end or stop <= start:
            raise ValueError('裁剪范围无效')
        end = stop
    retained = []
    with av.open(str(source), format='mov') as src, av.open(str(destination), 'w', format='mp4') as dst:
        stream = dst.add_stream_from_template(src.streams.video[0], opaque=True)
        cursor = sum_kept = 0
        for i, packet in _packets(src, fps):
            if cursor < len(cuts) and i >= cuts[cursor][1]:
                cursor += 1
            keep = cursor == len(cuts) or i < cuts[cursor][0]
            if keep:
                if (not retained or not retained[-1]) and not packet.is_keyframe:
                    raise ValueError('裁剪后不能从关键帧开始')
                packet.pts = packet.dts = round(sum_kept / (fps * packet.time_base))
                packet.stream = stream
                dst.mux(packet)
                sum_kept += 1
            retained.append(keep)
    if end > len(retained) or not any(retained):
        raise ValueError('裁剪范围超出视频')
    expected = _hashes(source, fps)
    actual = _hashes(destination, fps)
    for keep in retained:
        digest = next(expected, None)
        if digest is None or (keep and next(actual, None) != digest):
            raise ValueError('裁剪后视频帧校验失败')
    if next(expected, None) or next(actual, None):
        raise ValueError('视频解码帧数异常')


def _check_tail(path, fps, start, boundary):
    """仅当动作结束处出现显著场景切换时，才建议去除多余尾帧。"""
    import av

    first = max(start, boundary - 12)
    frames = []
    with av.open(str(path), format='mov') as container:
        stream = container.streams.video[0]
        container.seek(int(first / fps / stream.time_base), stream=stream)
        for frame in container.decode(stream):
            i = round(frame.time * fps)
            if i < first:
                continue
            if i > boundary:
                break
            frames.append(frame.reformat(width=160, height=120, format='gray').to_ndarray())
    if len(frames) != boundary - first + 1 or len(frames) < 4:
        raise ValueError('无法核对多余画面的起点')
    changes = np.abs(np.diff(np.asarray(frames, dtype=float), axis=0)).mean(axis=(1, 2))
    if changes[-1] < max(12, 2 * np.median(changes[:-1])) or changes[-1] <= max(changes[:-1]):
        raise ValueError('动作结束处没有清晰的画面跳变，无法确认是重录尾帧')


def _plan(root, operation, episode):
    import pyarrow.parquet as pq

    info = _info(root)
    if (root / 'meta/subtasks.parquet').exists():
        raise ValueError('暂不支持带子任务表的数据集')
    fps = info['fps']
    tasks = _tasks(root)
    if len(tasks) != info['total_tasks'] or not _stats(root):
        raise ValueError('任务表或统计数据不完整')
    _check_indices(root, info, len(tasks), {}, allow_excess=operation == 'repair')
    count, frames = info['total_episodes'], info['total_frames']
    deleting = operation == 'delete'
    if deleting:
        if type(episode) is not int or not 1 <= episode <= count or count <= 1:
            raise ValueError('请输入有效轨迹序号，不能删除唯一一条轨迹')
        from .drop_episode import validate_drop

        validate_drop(root, episode)
    elif operation != 'repair' or episode is not None:
        raise ValueError('修复无需指定轨迹序号')

    videos = [k for k, ft in info['features'].items() if ft['dtype'] == 'video']
    ends, cuts, issues = {}, defaultdict(list), []
    removed = defaultdict(int)
    parts = {}
    starts, data_parts = [], []
    for part in sorted(root.glob('meta/episodes/chunk-*/file-*.parquet')):
        table = pq.ParquetFile(part).read()
        rows = table.to_pylist()
        parts[part.relative_to(root)] = table.schema, rows
        for row in rows:
            number, length = row['episode_index'] + 1, row['length']
            starts.append(row['dataset_from_index'])
            data_parts.append(f'chunk-{row["data/chunk_index"]:03d}/file-{row["data/file_index"]:03d}.parquet')
            meta_part = f'chunk-{row["meta/episodes/chunk_index"]:03d}/file-{row["meta/episodes/file_index"]:03d}.parquet'
            if part.relative_to(root / 'meta/episodes').as_posix() != meta_part:
                raise ValueError('轨迹元数据分片位置错误')
            if number == episode:
                frames -= length
                issues.append(f'将从副本中删除第 {number} 条轨迹（{length} 帧），后续轨迹重新编号')
            for key in videos:
                prefix = f'videos/{key}/'
                path = (
                    Path(prefix)
                    / f'chunk-{row[prefix + "chunk_index"]:03d}'
                    / f'file-{row[prefix + "file_index"]:03d}.mp4'
                )
                start, stop = (round(row[prefix + field + '_timestamp'] * fps) for field in ('from', 'to'))
                ends[path] = stop
                if number == episode:
                    cuts[path].append((start, stop))
                elif stop > start + length:
                    try:
                        _check_tail(root / path, fps, start, start + length)
                    except ValueError as exc:
                        raise ValueError(f'第 {number} 条轨迹 {key}：{exc}') from exc
                    cuts[path].append((start + length, stop))
                    removed[path] += stop - start - length
                    issues.append(
                        f'第 {number} 条轨迹 {key} 疑似残留 {stop - start - length} 帧，将保留前 {length} 帧'
                    )
                if not deleting and removed[path]:
                    offset = removed[path]
                    row[prefix + 'from_timestamp'] = (stop - offset - length) / fps
                    row[prefix + 'to_timestamp'] = (stop - offset) / fps

    starts = np.asarray(starts)
    for part in sorted(root.glob('data/chunk-*/file-*.parquet')):
        file = pq.ParquetFile(part)
        if set(info['features']).difference(videos, file.schema_arrow.names):
            raise ValueError('帧数据缺少特征列')
        for batch in file.iter_batches(columns=['index', 'episode_index', 'timestamp', 'frame_index']):
            cols = batch.to_pydict()
            if any(
                data_parts[i] != part.relative_to(root / 'data').as_posix() for i in set(cols['episode_index'])
            ):
                raise ValueError('数据分片与轨迹索引不一致')
            local = np.asarray(cols['index']) - starts[cols['episode_index']]
            if not np.array_equal(local, cols['frame_index']) or not np.allclose(
                local, np.asarray(cols['timestamp']) * fps, atol=0.05, rtol=0
            ):
                raise ValueError('轨迹帧号或时间戳不连续')
    if {p.relative_to(root) for p in (root / 'videos').rglob('*.mp4')} != set(ends):
        raise ValueError('视频缺失或存在未引用的视频')
    for path, expected in ends.items():
        import av

        with av.open(str(root / path), format='mov') as container:
            required = {b for a, b in cuts[path] if b < expected}
            size = 0
            for index, packet in _packets(container, fps):
                if index in required and not packet.is_keyframe:
                    raise ValueError(f'{path} 缺少安全裁剪所需的关键帧')
                size += 1
            if size != expected:
                raise ValueError(f'{path} 实际帧数与视频时间区间不符')
    report = dict(
        episodes=count - int(deleting),
        frames=frames,
        fps=fps,
        status='ready' if issues else 'clean',
        issues=issues,
    )
    return report, parts, cuts


def check_edit(source: Path, operation: str, episode: int | None) -> dict:
    try:
        return _plan(source, operation, episode)[0]
    except ImportError as exc:
        raise ValueError('请安装合并与视频处理依赖') from exc
    except (OSError, KeyError, ValueError, IndexError, TypeError, AttributeError, OverflowError) as exc:
        return dict(episodes=0, frames=0, fps=0, status='blocked', issues=[str(exc)])


def repair_dataset(source: Path, destination: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    report, parts, cuts = _plan(source, 'repair', None)
    if (
        destination.resolve().is_relative_to(source.resolve())
        or report['status'] != 'ready'
        or any(destination.iterdir())
    ):
        raise ValueError('无需修复或目标目录不为空')
    shutil.copytree(source / 'data', destination / 'data')
    (destination / 'meta').mkdir()
    for name in ('info.json', 'stats.json', 'tasks.parquet'):
        shutil.copyfile(source / 'meta' / name, destination / 'meta' / name)
    for part, (schema, rows) in parts.items():
        (destination / part).parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), destination / part)
    for path, ranges in cuts.items():
        (destination / path).parent.mkdir(parents=True, exist_ok=True)
        trim_video(source / path, destination / path, report['fps'], ranges)
