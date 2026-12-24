"""用独立的小型真实视频验证重录残留检测和无损裁剪。"""

import json

import numpy as np
import pytest

from ilbench.data.episode_video import _hashes, check_edit, repair_dataset

av = pytest.importorskip('av')
pa = pytest.importorskip('pyarrow')
pq = pytest.importorskip('pyarrow.parquet')
pd = pytest.importorskip('pandas')


def _sample(root, jump=True):
    for folder in ('meta/episodes', 'data', 'videos/cam'):
        (root / folder / 'chunk-000').mkdir(parents=True)
    info = dict(
        codebase_version='v3.0',
        total_tasks=1,
        fps=30,
        chunks_size=1000,
        total_frames=12,
        total_episodes=2,
        features={'cam': {'dtype': 'video'}},
        data_path='data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet',
        video_path='videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4',
    )
    (root / 'meta/info.json').write_text(json.dumps(info))
    (root / 'meta/stats.json').write_text('{"cam":{"count":[12]}}')
    pd.DataFrame({'task_index': [0]}, index=pd.Index(['pick'], name='task')).to_parquet(
        root / 'meta/tasks.parquet'
    )
    rows = []
    for i in range(2):
        row = dict(
            episode_index=i, tasks=['pick'], length=6, dataset_from_index=i * 6, dataset_to_index=(i + 1) * 6
        )
        for prefix in ('meta/episodes', 'data', 'videos/cam'):
            row[prefix + '/file_index'] = row[prefix + '/chunk_index'] = 0
        row['videos/cam/from_timestamp'] = i * 8 / 30
        row['videos/cam/to_timestamp'] = (i + 1) * 8 / 30
        rows.append(row)
    pq.write_table(pa.Table.from_pylist(rows), root / 'meta/episodes/chunk-000/file-000.parquet')
    pq.write_table(
        pa.table(
            dict(
                index=range(12),
                episode_index=[0] * 6 + [1] * 6,
                task_index=[0] * 12,
                timestamp=[i / 30 for i in range(6)] * 2,
                frame_index=list(range(6)) * 2,
            )
        ),
        root / 'data/chunk-000/file-000.parquet',
    )
    video = 'videos/cam/chunk-000/file-000.mp4'
    with av.open(str(root / video), 'w') as container:
        stream = container.add_stream('mpeg4', rate=30)
        stream.width = stream.height = 64
        stream.pix_fmt = 'yuv420p'
        stream.gop_size = 1
        for i in range(16):
            color = 230 if jump and i % 8 >= 6 else 20
            frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), color, np.uint8), format='rgb24')
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return video


def test_repair_two_tails_in_one_video(tmp_path):
    src, dst = tmp_path / 'src', tmp_path / 'dst'
    dst.mkdir()
    video = _sample(src)
    before = {p: p.read_bytes() for p in src.rglob('*') if p.is_file()}
    report = check_edit(src, 'repair', None)
    assert report['status'] == 'ready' and len(report['issues']) == 2
    repair_dataset(src, dst)
    assert check_edit(dst, 'repair', None)['status'] == 'clean'
    original = list(_hashes(src / video, 30))
    assert list(_hashes(dst / video, 30)) == original[:6] + original[8:14]
    assert all(p.read_bytes() == b for p, b in before.items())


def test_no_jump_or_missing_video_blocks_repair(tmp_path):
    video = _sample(tmp_path, jump=False)
    assert check_edit(tmp_path, 'repair', None)['status'] == 'blocked'
    (tmp_path / video).unlink()
    assert check_edit(tmp_path, 'repair', None)['status'] == 'blocked'
