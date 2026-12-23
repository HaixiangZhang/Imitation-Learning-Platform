"""使用独立临时分片检查合并后的 LeRobot 索引、任务和统计。"""

import json

import pytest

from ilbench.data.merge import merge_pair, validate_pair

pa = pytest.importorskip('pyarrow')
pq = pytest.importorskip('pyarrow.parquet')
pd = pytest.importorskip('pandas')


def _source(root, tasks, value):
    info = dict(codebase_version='v3.0', fps=30, robot_type='dm', chunks_size=2,
                total_frames=4, total_tasks=len(tasks), total_episodes=2,
                features={'x': {'dtype': 'float32'}, 'cam': {'dtype': 'video'}},
                data_path='data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet',
                video_path='videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4')
    stats = {k: dict(min=[value], max=[value], mean=[value], std=[0], count=[4])
             for k in ('x', 'episode_index', 'index', 'task_index')}
    for folder in ('meta/episodes', 'data', 'videos/cam'):
        (root / folder / 'chunk-000').mkdir(parents=True)
    for name, obj in [('info', info), ('stats', stats)]:
        (root / f'meta/{name}.json').write_text(json.dumps(obj))
    pd.DataFrame({'task_index': range(len(tasks))}, index=pd.Index(tasks, name='task')).to_parquet(
        root / 'meta/tasks.parquet', engine='pyarrow')
    for i in range(2):
        data = pa.table({'episode_index': [i, i], 'index': [2*i, 2*i+1], 'task_index': [i, i],
                         'x': [float(value)] * 2})
        pq.write_table(data, root / f'data/chunk-000/file-{i:03}.parquet')
        (root / f'videos/cam/chunk-000/file-{i:03}.mp4').write_bytes(bytes([value, i]))
        episode = {'episode_index': i, 'dataset_from_index': 2*i, 'dataset_to_index': 2*i+2,
                   'tasks': [tasks[i]], 'length': 2, 'videos/cam/from_timestamp': 0.0, 'videos/cam/to_timestamp': 2 / 30,
                   'stats/index/min': [2*i], 'stats/task_index/mean': [float(i)]}
        for key in ('data', 'meta/episodes', 'videos/cam'):
            episode[f'{key}/chunk_index'] = 0
            episode[f'{key}/file_index'] = i
        pq.write_table(pa.Table.from_pylist([episode]), root / f'meta/episodes/chunk-000/file-{i:03}.parquet')
    return root


def test_merge_remaps_tasks_and_shards(tmp_path):
    a = _source(tmp_path / 'a', ['a', 'shared'], 1)
    b = _source(tmp_path / 'b', ['shared', 'b'], 3)
    originals = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert validate_pair(a, b) == {'episodes': 4, 'frames': 8, 'fps': 30}
    out = tmp_path / 'out'
    out.mkdir()
    merge_pair(a, b, out)
    assert all(p.read_bytes() == original for p, original in originals.items())
    assert pd.read_parquet(out / 'meta/tasks.parquet').index.tolist() == ['a', 'shared', 'b']
    info = json.loads((out / 'meta/info.json').read_text())
    assert info['splits'] == {'train': '0:4'} and info['total_tasks'] == 3
    stats = json.loads((out / 'meta/stats.json').read_text())
    assert stats['x']['mean'] == [2] and stats['x']['std'] == [1]
    assert stats['task_index']['mean'] == [1] and stats['index']['max'] == [7]
    for episode, task in enumerate([0, 1, 1, 2]):
        chunk, file = divmod(episode, 2)
        shard = f'chunk-{chunk:03}/file-{file:03}'
        row = pq.read_table(out / f'meta/episodes/{shard}.parquet').to_pylist()[0]
        assert row['episode_index'] == episode
        assert row['stats/index/min'] == [episode*2]
        assert row['stats/task_index/mean'] == [task]
        assert row['dataset_from_index'] == episode*2 and row['dataset_to_index'] == episode*2+2
        assert row['videos/cam/from_timestamp'] == 0.0
        for key in ('data', 'meta/episodes', 'videos/cam'):
            assert (row[f'{key}/chunk_index'], row[f'{key}/file_index']) == (chunk, file)
        assert (out / f'videos/cam/{shard}.mp4').read_bytes() == bytes([1 + 2*chunk, file])
        data = pq.read_table(out / f'data/{shard}.parquet').to_pydict()
        assert data['episode_index'] == [episode, episode]
        assert data['index'] == [episode*2, episode*2+1]
        assert data['task_index'] == [task, task]


def test_merge_reports_misaligned_video_ranges(tmp_path):
    a = _source(tmp_path / 'a', ['a', 'b'], 1)
    b = _source(tmp_path / 'b', ['a', 'b'], 1)
    for part in sorted((b / 'meta/episodes').rglob('*.parquet')):
        table = pq.read_table(part)
        key = 'videos/cam/to_timestamp'
        pq.write_table(table.set_column(table.schema.get_field_index(key), key, pa.array([3 / 30])), part)
    with pytest.raises(ValueError, match='b 视频.*第 1 条轨迹 cam 视频 3 帧，记录 2 帧.*第 2 条轨迹'):
        validate_pair(a, b)


@pytest.mark.parametrize('key,value', [('fps', 25), ('robot_type', 'other'), ('features', {})])
def test_merge_incompatible(tmp_path, key, value):
    a = _source(tmp_path / 'a', ['a', 'b'], 1)
    b = _source(tmp_path / 'b', ['a', 'b'], 1)
    metadata = b / 'meta/info.json'
    info = json.loads(metadata.read_text())
    info[key] = value
    metadata.write_text(json.dumps(info))
    with pytest.raises(ValueError, match=key):
        validate_pair(a, b)


@pytest.mark.parametrize('folder,key,value', [
    ('data', 'index', [0, 0]), ('data', 'task_index', [0, None]),
    ('meta/episodes', 'dataset_from_index', [1]), ('meta/episodes', 'dataset_to_index', [None]),
])
def test_merge_rejects_broken_indices(tmp_path, folder, key, value):
    a = _source(tmp_path / 'a', ['a', 'b'], 1)
    b = _source(tmp_path / 'b', ['a', 'b'], 1)
    path = b / folder / 'chunk-000/file-000.parquet'
    table = pq.read_table(path)
    pq.write_table(table.set_column(table.schema.get_field_index(key), key, pa.array(value, pa.int64())), path)
    with pytest.raises(ValueError):
        validate_pair(a, b)
