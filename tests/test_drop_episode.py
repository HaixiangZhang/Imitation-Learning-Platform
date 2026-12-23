"""用真实 Parquet 与模拟视频裁剪检查删除轨迹后的分片、时间轴和统计。"""

import json

import pytest

from ilbench.data.drop_episode import drop_episode, validate_drop
from ilbench.data.merge import merge_pair

pa = pytest.importorskip('pyarrow')
pq = pytest.importorskip('pyarrow.parquet')
pd = pytest.importorskip('pandas')


def _stats(value):
    return dict(min=[value], max=[value], mean=[value], std=[0.0], count=[2])


def _dataset(root, names, values):
    n = len(names)
    for part in ('data', 'meta/episodes', 'videos/cam'):
        (root / part / 'chunk-000').mkdir(parents=True)
    info = dict(codebase_version='v3.0', fps=30, chunks_size=1, total_frames=2*n, total_episodes=n,
                total_tasks=n, splits={'train': f'0:{n}'},
                features={'x': {'dtype': 'float32'}, 'cam': {'dtype': 'video'}},
                data_path='data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet',
                video_path='videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4')
    stats = {name: _stats(0.0) for name in ('x', 'cam', 'index', 'task_index', 'episode_index')}
    for key, payload in [('info', info), ('stats', stats)]:
        (root / f'meta/{key}.json').write_text(json.dumps(payload))
    pd.DataFrame({'task_index': range(n)}, index=pd.Index(names, name='task')).to_parquet(
        root / 'meta/tasks.parquet', engine='pyarrow')
    frames, rows = [], []
    for i, (name, value) in enumerate(zip(names, values)):
        row = dict(episode_index=i, length=2, tasks=[name], dataset_from_index=2*i, dataset_to_index=2*i+2)
        row['videos/cam/from_timestamp'] = 2*i / 30
        row['videos/cam/to_timestamp'] = (2*i+2) / 30
        for key in ('data', 'meta/episodes', 'videos/cam'):
            row[f'{key}/chunk_index'] = row[f'{key}/file_index'] = 0
        for key, v in _stats(float(value)).items():
            row[f'stats/x/{key}'] = v
            row[f'stats/cam/{key}'] = v
        row['stats/episode_index/min'] = [i]
        row['stats/index/min'] = [2*i]
        row['stats/task_index/mean'] = [float(i)]
        rows.append(row)
        for j in range(2):
            frames.append(dict(index=2*i+j, episode_index=i, task_index=i, frame_index=j, x=value))
    pq.write_table(pa.Table.from_pylist(rows), root / 'meta/episodes/chunk-000/file-000.parquet')
    pq.write_table(pa.Table.from_pylist(frames), root / 'data/chunk-000/file-000.parquet')
    (root / 'videos/cam/chunk-000/file-000.mp4').write_bytes(bytes(f['x'] for f in frames))
    return root


@pytest.fixture
def trims(monkeypatch):
    calls = []

    def trim(src, dst, fps, cuts):
        calls.append((fps, cuts))
        data = src.read_bytes()
        for start, stop in cuts:
            data = data[:start] + data[stop:]
        dst.write_bytes(data)

    monkeypatch.setattr('ilbench.data.episode_video.trim_video', trim)
    return calls


def test_drop_middle_episode(tmp_path, trims):
    source = _dataset(tmp_path / 'source', ['a', 'b', 'c'], [1, 100, 3])
    before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
    dest = tmp_path / 'dest'
    dest.mkdir()
    validate_drop(source, 2)
    drop_episode(source, dest, 2)
    assert all(p.read_bytes() == v for p, v in before.items())
    assert trims == [(30, [(2, 4)])]
    assert (dest / 'videos/cam/chunk-000/file-000.mp4').read_bytes() == bytes([1, 1, 3, 3])
    rows = pq.read_table(dest / 'meta/episodes').to_pylist()
    assert [row['tasks'] for row in rows] == [['a'], ['c']]
    assert rows[1]['videos/cam/from_timestamp'] == 2 / 30
    assert rows[1]['videos/cam/to_timestamp'] == 4 / 30
    assert rows[1]['stats/episode_index/min'] == [1]
    assert rows[1]['stats/index/min'] == [2]
    assert rows[1]['stats/task_index/mean'] == [1.0]
    assert rows[1]['dataset_from_index'] == 2 and rows[1]['dataset_to_index'] == 4
    assert pd.read_parquet(dest / 'meta/tasks.parquet').index.tolist() == ['a', 'c']
    frames = pq.read_table(dest / 'data').to_pydict()
    assert frames['index'] == list(range(4))
    assert frames['task_index'] == frames['episode_index'] == [0, 0, 1, 1]
    stats = json.loads((dest / 'meta/stats.json').read_text())
    assert stats['x'] == dict(mean=[2], std=[1], min=[1], max=[3], count=[4])
    assert stats['index']['max'] == [3]
    assert stats['task_index']['mean'] == [0.5]
    assert json.loads((dest / 'meta/info.json').read_text())['splits'] == {'train': '0:2'}
    validate_drop(dest, 1)


@pytest.mark.parametrize('episode,kept', [(1, 7), (2, 3)])
def test_drop_entire_shard_of_merged_dataset(tmp_path, trims, episode, kept):
    a = _dataset(tmp_path / 'a', ['one'], [3])
    b = _dataset(tmp_path / 'b', ['one'], [7])
    source, dest = tmp_path / 'merged', tmp_path / 'dest'
    source.mkdir()
    dest.mkdir()
    merge_pair(a, b, source)
    drop_episode(source, dest, episode)
    assert trims == [(30, [])]
    for prefix in ('data', 'meta/episodes', 'videos/cam'):
        assert [p.name for p in (dest / prefix).iterdir()] == ['chunk-000']
    assert (dest / 'videos/cam/chunk-000/file-000.mp4').read_bytes() == bytes([kept, kept])
    assert pq.read_table(dest / 'data')['x'].to_pylist() == [kept, kept]
    with pytest.raises(ValueError, match='唯一'):
        validate_drop(dest, 1)


@pytest.mark.parametrize('number', [True, 0, 3, 1.5])
def test_invalid_episode(tmp_path, number):
    source = _dataset(tmp_path / 'source', ['a', 'b'], [1, 2])
    with pytest.raises(ValueError, match='编号'):
        validate_drop(source, number)


def test_missing_stats(tmp_path):
    source = _dataset(tmp_path / 'source', ['a', 'b'], [1, 2])
    path = source / 'meta/episodes/chunk-000/file-000.parquet'
    table = pq.read_table(path).drop(['stats/x/max'])
    pq.write_table(table, path)
    with pytest.raises(ValueError, match='统计'):
        validate_drop(source, 1)
