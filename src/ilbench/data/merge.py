"""本地 LeRobot v3 合并。保留独立分片及视频时间轴，只重写索引。"""

import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


def _info(root):
    info = json.loads((root / 'meta/info.json').read_text('utf8'))
    if info.get('codebase_version') != 'v3.0':
        raise ValueError('合并仅支持 LeRobot v3.0 数据集')
    for key in ('fps', 'total_episodes', 'total_frames', 'chunks_size'):
        if type(info[key]) is not int or info[key] <= 0:
            raise ValueError(f'数据集 {key} 必须是正整数')
    for key, feature in info['features'].items():
        if not key or '/' in key or '\\' in key or key in ('.', '..'):
            raise ValueError('数据集特征名称无效')
        if feature['dtype'] == 'video' and info.get('video_path') != 'videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4':
            raise ValueError('视频路径模板不符合 LeRobot v3 标准')
    if info.get('data_path') != 'data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet':
        raise ValueError('帧数据路径模板不符合 LeRobot v3 标准')
    return info


def _tasks(root):
    import pyarrow.parquet as pq

    table = pq.ParquetFile(root / 'meta/tasks.parquet').read()
    key = 'task' if 'task' in table.column_names else '__index_level_0__'
    labels = table[key].to_pylist()
    if (not labels or any(not isinstance(label, str) for label in labels)
            or table['task_index'].to_pylist() != list(range(len(labels)))):
        raise ValueError('任务名称缺失或任务编号不连续')
    return labels


def _stats(root):
    data = json.loads((root / 'meta/stats.json').read_text('utf8'))
    return {name: {key: np.asarray(value, dtype=float) for key, value in items.items()}
            for name, items in data.items()}


def _pool(a, b):
    # 与 LeRobot 一致，方差包含组间均值差，分位数按样本量加权近似。
    n, m = a['count'], b['count']
    if np.any(n <= 0) or np.any(m <= 0) or a['mean'].shape != b['mean'].shape:
        raise ValueError('统计量的样本数或维度异常')
    weight = m / (n + m)
    mean = (1 - weight) * a['mean'] + weight * b['mean']
    variance = ((1 - weight) * (a['std'] ** 2 + (a['mean'] - mean) ** 2)
                + weight * (b['std'] ** 2 + (b['mean'] - mean) ** 2))
    result = dict(min=np.minimum(a['min'], b['min']), max=np.maximum(a['max'], b['max']),
                  count=(n + m).astype(int), mean=mean, std=np.sqrt(variance))
    for key in a.keys() & b.keys():
        if key.startswith('q') and key[1:].isdigit():
            result[key] = (1 - weight) * a[key] + weight * b[key]
    return {k: v.tolist() for k, v in result.items()}


def _batches(root, prefix, required, schemas, extra=()):
    import pyarrow as pa
    import pyarrow.parquet as pq

    for part in sorted((root / prefix).glob('chunk-*/file-*.parquet')):
        file = pq.ParquetFile(part)
        schema = schemas.setdefault(prefix, file.schema_arrow)
        if not schema.equals(file.schema_arrow) or not set([*required, *extra]) <= set(schema.names):
            raise ValueError(f'{prefix} 分片结构不同或缺少必要索引字段')
        if any(not pa.types.is_integer(schema.field(key).type) for key in required):
            raise ValueError(f'{prefix} 分片索引类型无效')
        for batch in file.iter_batches(columns=[*required, *extra]):
            if any(column.null_count for column in batch.columns):
                raise ValueError(f'{prefix} 索引不能包含空值')
            yield batch


def _check_indices(root, info, task_count, schemas, *, allow_excess=False):
    required = ['episode_index', 'length', 'dataset_from_index', 'dataset_to_index']
    videos = [f'videos/{k}' for k, spec in info['features'].items() if spec['dtype'] == 'video']
    for prefix in ['data', *videos, 'meta/episodes']:
        required.extend([f'{prefix}/chunk_index', f'{prefix}/file_index'])
    ends = []
    video_ends = {}
    mismatches = []
    extra = ['tasks', *(f'{v}/{k}_timestamp' for v in videos for k in ('from', 'to'))]
    for batch in _batches(root, 'meta/episodes', required, schemas, extra):
        for row in batch.to_pylist():
            start = ends[-1] if ends else 0
            if (row['episode_index'] != len(ends) or row['dataset_from_index'] != start
                    or row['length'] <= 0 or row['dataset_to_index'] != start + row['length']):
                raise ValueError('episode 编号或帧范围不连续')
            ends.append(row['dataset_to_index'])
            for video in videos:
                shard = video, row[f'{video}/chunk_index'], row[f'{video}/file_index']
                begin = row[f'{video}/from_timestamp'] * info['fps']
                end = row[f'{video}/to_timestamp'] * info['fps']
                if not np.isfinite([begin, end]).all() or begin < 0 or end <= begin:
                    raise ValueError(f'{root.name} 第 {len(ends)} 条轨迹视频时间无效')
                if round(begin) != video_ends.get(shard, 0):
                    raise ValueError(f'{root.name} 第 {len(ends)} 条轨迹视频时间不连续')
                video_ends[shard] = round(end)
                length = round(end) - round(begin)
                if length > row['length'] and allow_excess:
                    continue
                if length != row['length'] and len(mismatches) < 5:
                    mismatches.append(f"第 {len(ends)} 条轨迹 {video[7:]} 视频 {length} 帧，记录 {row['length']} 帧")
    if mismatches:
        raise ValueError(f'{root.name} 视频与记录不匹配，无法合并。' + '。'.join(mismatches))
    if len(ends) != info['total_episodes'] or ends[-1] != info['total_frames']:
        raise ValueError('episode 索引与元数据数量不符')
    limits = np.asarray(ends)
    offset = 0
    for batch in _batches(root, 'data', ['index', 'episode_index', 'task_index'], schemas):
        indices = np.arange(offset, offset + batch.num_rows)
        if (not np.array_equal(batch.column(batch.schema.get_field_index('index')).to_numpy(), indices)
                or not np.array_equal(batch.column(batch.schema.get_field_index('episode_index')).to_numpy(),
                                      np.searchsorted(limits, indices, side='right'))):
            raise ValueError('帧 index 或 episode_index 与轨迹范围不符')
        ids = batch.column(batch.schema.get_field_index('task_index')).to_numpy()
        if not np.all((ids >= 0) & (ids < task_count)):
            raise ValueError('帧数据中存在无效任务编号')
        offset += batch.num_rows
    if offset != ends[-1]:
        raise ValueError('帧数量与轨迹范围不符')


def _prepare(first, second):
    try:
        import pandas as pd

        a, b = _info(first), _info(second)
        for key in ('fps', 'robot_type', 'features'):
            if a.get(key) != b.get(key):
                raise ValueError(f'两个数据集的 {key} 不一致，请核对帧率、机器人、关节顺序和相机配置')
        tasks = [_tasks(first), _tasks(second)]
        stats_a, stats_b = _stats(first), _stats(second)
        if stats_a.keys() != stats_b.keys():
            raise ValueError('两个数据集的统计字段不一致')
        stats = {name: _pool(items, stats_b[name]) for name, items in stats_a.items()}
        labels = dict.fromkeys(tasks[0] + tasks[1])
        task_table = pd.DataFrame({'task_index': range(len(labels))}, index=pd.Index(list(labels), name='task'))
        schemas = {}
        for root, names, info in zip((first, second), tasks, (a, b)):
            _check_indices(root, info, len(names), schemas)
        return a, b, tasks, task_table, stats
    except ImportError as exc:
        raise ValueError('合并需要安装 pyarrow 和 pandas') from exc
    except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError('无法读取数据集元数据、统计量或任务表，请先检查完整性') from exc


def validate_pair(first: Path, second: Path) -> dict:
    """返回两个输入数据集的合计规模。"""
    a, b, *_ = _prepare(first, second)
    return {'episodes': a['total_episodes'] + b['total_episodes'],
            'frames': a['total_frames'] + b['total_frames'], 'fps': a['fps']}


def _distribution(counts):
    values = np.array(sorted(counts))
    weights = np.array([counts[v] for v in values])
    mean = np.average(values, weights=weights)
    result = dict(min=int(values[0]), max=int(values[-1]), count=int(weights.sum()),
                  mean=float(mean), std=float(np.sqrt(np.average((values - mean) ** 2, weights=weights))))
    for q in (1, 10, 50, 90, 99):
        pos = (weights.sum() - 1) * q / 100
        result[f'q{q:02}'] = int(values[weights.cumsum().searchsorted(pos, side='right')])
    return {key: [value] for key, value in result.items()}


def _frames(src, dst, frames, episodes, mapping, counts):
    import pyarrow as pa
    import pyarrow.parquet as pq

    file = pq.ParquetFile(src)
    with pq.ParquetWriter(dst, file.schema_arrow) as writer:
        for batch in file.iter_batches(batch_size=2048):
            table = pa.Table.from_batches([batch])
            ids = table['episode_index'].to_numpy() + episodes
            tasks = mapping[table['task_index'].to_numpy()]
            for episode, task in zip(ids.tolist(), tasks.tolist()):
                counts[episode][task] += 1
            for key, values in [('index', table['index'].to_numpy() + frames),
                                ('episode_index', ids), ('task_index', tasks)]:
                field = table.schema.field(key)
                table = table.set_column(table.schema.get_field_index(key), field, pa.array(values, type=field.type))
            writer.write_table(table)


def _episode(row, frames, episodes, locations, counts):
    row['episode_index'] += episodes
    row['dataset_from_index'] += frames
    row['dataset_to_index'] += frames
    for prefix, mapping in locations.items():
        chunk, file = f'{prefix}/chunk_index', f'{prefix}/file_index'
        row[chunk], row[file] = mapping[row[chunk], row[file]]
    for name, offset in [('index', frames), ('episode_index', episodes)]:
        for key in row:
            if key.startswith(f'stats/{name}/') and key.rsplit('/', 1)[1] not in ('count', 'std'):
                row[key] = [v + offset for v in row[key]]
    for key, value in _distribution(counts[row['episode_index']]).items():
        name = f'stats/task_index/{key}'
        if name in row:
            row[name] = value


def merge_pair(first: Path, second: Path, destination: Path) -> None:
    """将两份已检查的数据集顺序写入调用方独占的空临时目录。"""
    if any(destination.iterdir()):
        raise ValueError('合并临时目录必须为空')
    info, other, tasks, task_table, stats = _prepare(first, second)
    import pyarrow as pa
    import pyarrow.parquet as pq

    videos = [f'videos/{k}' for k, spec in info['features'].items() if spec['dtype'] == 'video']
    sizes = Counter()
    counts = defaultdict(Counter)
    frames = episodes = 0
    for root, source, labels in zip((first, second), (info, other), tasks):
        mapping = task_table.index.get_indexer(labels)
        locations = {}
        for prefix in ['data', *videos, 'meta/episodes']:
            suffix = 'mp4' if prefix in videos else 'parquet'
            locations[prefix] = {}
            for src in sorted((root / prefix).glob(f'chunk-*/file-*.{suffix}')):
                old = int(src.parent.name[6:]), int(src.stem[5:])
                chunk, file = divmod(sizes[prefix], info['chunks_size'])
                sizes[prefix] += 1
                locations[prefix][old] = chunk, file
                dst = destination / prefix / f'chunk-{chunk:03}' / f'file-{file:03}.{suffix}'
                dst.parent.mkdir(parents=True, exist_ok=True)
                if prefix == 'data':
                    _frames(src, dst, frames, episodes, mapping, counts)
                elif prefix == 'meta/episodes':
                    table = pq.ParquetFile(src).read()
                    rows = table.to_pylist()
                    for row in rows:
                        _episode(row, frames, episodes, locations, counts)
                    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), dst)
                else:
                    shutil.copyfile(src, dst)
        frames += source['total_frames']
        episodes += source['total_episodes']

    info.update(total_frames=frames, total_episodes=episodes, total_tasks=len(task_table),
                splits={'train': f'0:{episodes}'})
    if 'index' in stats:
        stats['index'] = dict(min=[0], max=[frames - 1], count=[frames], mean=[(frames - 1) / 2],
                              std=[((frames ** 2 - 1) / 12) ** 0.5])
        for q in (1, 10, 50, 90, 99):
            stats['index'][f'q{q:02}'] = [(frames - 1) * q / 100]
    if 'episode_index' in stats:
        stats['episode_index'] = _distribution({k: v.total() for k, v in counts.items()})
    if 'task_index' in stats:
        total = Counter()
        for group in counts.values():
            total.update(group)
        stats['task_index'] = _distribution(total)
    task_table.to_parquet(destination / 'meta/tasks.parquet', engine='pyarrow')
    for name, payload in [('info', info), ('stats', stats)]:
        (destination / f'meta/{name}.json').write_text(json.dumps(payload, indent=2, allow_nan=False), 'utf8')
