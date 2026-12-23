"""在独立空目录内重建少一条轨迹的 LeRobot v3 数据集。"""

import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .merge import _check_indices, _distribution, _episode, _info, _pool, _stats, _tasks


def _part(row, prefix):
    return row[f'{prefix}/chunk_index'], row[f'{prefix}/file_index']


def _path(root, prefix, pair):
    chunk, file = pair
    suffix = 'mp4' if prefix.startswith('videos/') else 'parquet'
    return root / prefix / f'chunk-{chunk:03d}' / f'file-{file:03d}.{suffix}'


def _rewrite_data(src, dst, removed, labels, tasks, counts):
    import pyarrow as pa
    import pyarrow.parquet as pq

    file = pq.ParquetFile(src)
    drop = removed['episode_index']
    with pq.ParquetWriter(dst, file.schema_arrow) as writer:
        for batch in file.iter_batches(batch_size=2048):
            table = pa.Table.from_batches([batch])
            table = table.filter(pa.array(table['episode_index'].to_numpy() != drop))
            if not table.num_rows:
                continue
            old = table['episode_index'].to_numpy()
            shift = (old > drop).astype(np.int64)
            ids = old - shift
            indices = table['index'].to_numpy() - shift * removed['length']
            mapped = []
            for episode, task in zip(ids.tolist(), table['task_index'].to_pylist()):
                new_id = tasks.setdefault(labels[task], len(tasks))
                counts[episode][new_id] += 1
                mapped.append(new_id)
            for key, values in [('index', indices), ('episode_index', ids), ('task_index', mapped)]:
                field = table.schema.field(key)
                table = table.set_column(table.schema.get_field_index(key), field, pa.array(values, type=field.type))
            writer.write_table(table)


def _aggregate(rows, features):
    # 删除一条后无法由全局极值反推剩余极值。用剩余轨迹的统计量重新聚合。
    result = {}
    for name in features.keys() - {'episode_index', 'index', 'task_index'}:
        prefix = f'stats/{name}/'
        pooled = None
        for row in rows:
            current = {k[len(prefix):]: np.asarray(v, dtype=float)
                       for k, v in row.items() if k.startswith(prefix)}
            if (not {'count', 'min', 'max', 'mean', 'std'} <= current.keys()
                    or any(not np.isfinite(v).all() for v in current.values())
                    or np.any(current['count'] <= 0)):
                raise ValueError(f'缺少有效的逐条统计字段 {name}，无法重建统计量')
            if pooled is None:
                pooled = current
            else:
                pooled = {k: np.asarray(v) for k, v in _pool(pooled, current).items()}
        pooled['count'] = pooled['count'].astype(int)
        result[name] = {k: v.tolist() for k, v in pooled.items()}
    return result


def _index_stats(result, counts, frames, features):
    if 'index' in features:
        result['index'] = dict(min=[0], max=[frames - 1], count=[frames], mean=[(frames - 1) / 2],
                               std=[((frames ** 2 - 1) / 12) ** 0.5])
        for q in (1, 10, 50, 90, 99):
            result['index'][f'q{q:02}'] = [(frames - 1) * q / 100]
    if 'episode_index' in features:
        result['episode_index'] = _distribution({i: c.total() for i, c in counts.items()})
    if 'task_index' in features:
        total = Counter()
        for group in counts.values():
            total.update(group)
        result['task_index'] = _distribution(total)


def _splits(info, drop):
    splits = {}
    for name, interval in info.get('splits', {'train': f"0:{info['total_episodes']}"}).items():
        start, end = map(int, interval.split(':'))
        if not 0 <= start <= end <= info['total_episodes']:
            raise ValueError('数据集划分不在轨迹范围内')
        start -= int(start > drop)
        end -= int(end > drop)
        if start < end:
            splits[name] = f'{start}:{end}'
    if not splits:
        raise ValueError('删除后没有可用的数据集划分')
    return splits


def _prepare(source, episode):
    from importlib.util import find_spec

    import pyarrow.parquet as pq

    if find_spec('pandas') is None:
        raise ValueError('删除轨迹需要安装 pandas')

    info = _info(source)
    if info['total_episodes'] == 1:
        raise ValueError('不能删除数据集唯一一条轨迹')
    if type(episode) is not int or not 1 <= episode <= info['total_episodes']:
        raise ValueError('轨迹编号必须是从 1 开始的有效整数')
    if (source / 'meta/subtasks.parquet').exists():
        raise ValueError('暂不支持带子任务表的数据集')
    labels = _tasks(source)
    schemas = {}
    _check_indices(source, info, len(labels), schemas)
    rows = []
    for part in sorted((source / 'meta/episodes').glob('chunk-*/file-*.parquet')):
        for row in pq.ParquetFile(part).read().to_pylist():
            if _path(source, 'meta/episodes', _part(row, 'meta/episodes')) != part:
                raise ValueError('轨迹元数据分片位置与索引不符')
            rows.append(row)
    drop = episode - 1
    removed = rows.pop(drop)
    info['splits'] = _splits(info, drop)
    features = _stats(source)
    missing = {k for k, spec in info['features'].items() if spec['dtype'] != 'string'} - features.keys()
    if missing or not features:
        raise ValueError('数据集统计表缺少字段：' + '、'.join(sorted(missing)))
    stats = _aggregate(rows, features)
    json.dumps(stats, allow_nan=False)
    return info, labels, schemas, rows, removed, features, stats


def _validated(source, episode):
    try:
        return _prepare(source, episode)
    except ImportError as exc:
        raise ValueError('删除轨迹需要安装 pyarrow 和 pandas') from exc
    except (KeyError, TypeError, AttributeError, IndexError, json.JSONDecodeError) as exc:
        raise ValueError('不支持的数据集元数据、分片或统计结构，请先检查完整性') from exc


def validate_drop(source: Path, episode: int) -> None:
    """预检轨迹编号、索引、统计量和数据集划分，仅读取本地数据。"""
    _validated(source, episode)


def _rebuild(source, destination, episode):
    info, labels, schemas, rows, removed, features, stats = _validated(source, episode)
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    drop = episode - 1
    fps = info['fps']
    videos = [f'videos/{k}' for k, spec in info['features'].items() if spec['dtype'] == 'video']
    # 仅为仍有轨迹的分片分配连续编号，整片被删除时不读取或复制该分片。
    locations = {}
    for prefix in ['data', 'meta/episodes', *videos]:
        keys = sorted({_part(row, prefix) for row in rows})
        locations[prefix] = {key: divmod(i, info['chunks_size']) for i, key in enumerate(keys)}

    tasks = {}
    counts = defaultdict(Counter)
    for old, new in locations['data'].items():
        dst = _path(destination, 'data', new)
        dst.parent.mkdir(parents=True, exist_ok=True)
        _rewrite_data(_path(source, 'data', old), dst, removed, labels, tasks, counts)

    cuts = {}
    for video in videos:
        start = round(removed[f'{video}/from_timestamp'] * fps)
        cuts[video] = (start, start + removed['length'])

    groups = defaultdict(list)
    for row in rows:
        after = row['episode_index'] > drop
        for video in videos:
            if after and _part(row, video) == _part(removed, video):
                for bound in ('from', 'to'):
                    key = f'{video}/{bound}_timestamp'
                    row[key] = (round(row[key] * fps) - removed['length']) / fps
        _episode(row, -removed['length'] if after else 0, -int(after), locations, counts)
        groups[_part(row, 'meta/episodes')].append(row)

    frames = info['total_frames'] - removed['length']
    _index_stats(stats, counts, frames, features)
    info.update(total_episodes=len(rows), total_frames=frames, total_tasks=len(tasks))
    for key, group in groups.items():
        dst = _path(destination, 'meta/episodes', key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(group, schema=schemas['meta/episodes']), dst)
    pd.DataFrame({'task_index': list(tasks.values())}, index=pd.Index(list(tasks), name='task')).to_parquet(
        destination / 'meta/tasks.parquet', engine='pyarrow')
    for name, payload in [('info', info), ('stats', stats)]:
        (destination / f'meta/{name}.json').write_text(json.dumps(payload, indent=2, allow_nan=False), 'utf8')
    _check_indices(destination, info, len(tasks), {})

    if videos:
        from .episode_video import trim_video

        for video in videos:
            for old, new in locations[video].items():
                dst = _path(destination, video, new)
                dst.parent.mkdir(parents=True, exist_ok=True)
                trim_video(_path(source, video, old), dst, fps, [cuts[video]] if old == _part(removed, video) else [])


def drop_episode(source: Path, destination: Path, episode: int) -> None:
    """从 1 开始编号。调用方负责源目录预检、隔离临时目录及最终发布。"""
    if destination.resolve().is_relative_to(source.resolve()) or not destination.is_dir() or any(destination.iterdir()):
        raise ValueError('输出必须是源数据集以外的独立空目录')
    _rebuild(source, destination, episode)
