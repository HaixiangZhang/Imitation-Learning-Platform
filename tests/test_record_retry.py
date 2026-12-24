"""重录不得将已丢弃的长轨迹尾帧混入下一次编码。"""

from types import SimpleNamespace

import pytest

from ilbench.runtime.record_retry import run_record


def _frames(root, episode, count, key='cam'):
    directory = root / 'images' / key / f'episode-{episode:06d}'
    directory.mkdir(parents=True, exist_ok=True)
    frames = [directory / f'frame-{i:06d}.png' for i in range(count)]
    for frame in frames:
        frame.write_bytes(b'frame')
    return frames


def _dataset(root, frames):
    class Dataset:
        def clear_episode_buffer(self, delete_images=True):
            self.writer.episode_buffer = {}
            if delete_images:
                self.wait()

    instance = Dataset()
    instance.root = root
    instance.meta = SimpleNamespace(video_keys=['cam'], total_episodes=1)
    instance.writer = SimpleNamespace(episode_buffer={'episode_index': 1, 'cam': frames}, _streaming_encoder=None)
    instance.wait = lambda: None
    return instance


def _run(ds, action):
    original = type(ds).clear_episode_buffer
    try:
        run_record(SimpleNamespace(LeRobotDataset=type(ds), main=action))
    finally:
        assert type(ds).clear_episode_buffer is original


def test_discard_waits_and_preserves_other_episodes(tmp_path):
    previous = _frames(tmp_path, 0, 2)
    frames = _frames(tmp_path, 1, 4)
    other = frames[0].with_name('note.txt')
    other.touch()
    ds = _dataset(tmp_path, frames)
    ds.wait = lambda: frames[-1].write_bytes(b'late')
    _run(ds, lambda: ds.clear_episode_buffer())
    assert all(path.exists() for path in [*previous, other])
    assert not any(path.exists() for path in frames)
    new = _frames(tmp_path, 1, 2)
    assert sorted(new[0].parent.glob('*.png')) == new


@pytest.mark.parametrize('case', ['stream', 'keep', 'saved', 'link', 'wrong', 'traversal'])
def test_discard_guards(tmp_path, case):
    frames = _frames(tmp_path, 1, 1)
    ds = _dataset(tmp_path, frames)
    if case == 'stream':
        ds.writer._streaming_encoder = object()
    elif case == 'saved':
        ds.meta.total_episodes = 2
    elif case == 'link':
        directory = tmp_path / 'images'
        directory.rename(tmp_path / 'outside')
        directory.symlink_to(tmp_path / 'outside', target_is_directory=True)
    elif case == 'wrong':
        ds.writer.episode_buffer['cam'] = _frames(tmp_path, 0, 1)
    elif case == 'traversal':
        ds.meta.video_keys = ['../cam']
        ds.writer.episode_buffer['../cam'] = frames
    if case in ('stream', 'keep'):
        _run(ds, lambda: ds.clear_episode_buffer(case != 'keep'))
    else:
        with pytest.raises((ValueError, OSError)):
            _run(ds, lambda: ds.clear_episode_buffer())
    assert frames[0].exists()


def test_real_writer_discards_only_unsaved_video(tmp_path):
    writer_module = pytest.importorskip('lerobot.datasets.dataset_writer')
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    meta = SimpleNamespace(total_episodes=1, video_keys=['cam'], image_keys=[], depth_keys=[],
                           features={'episode_index': {}, 'cam': {'dtype': 'video'}})
    ds = LeRobotDataset.__new__(LeRobotDataset)
    ds.root, ds.meta = tmp_path, meta
    ds.writer = writer_module.DatasetWriter(meta, tmp_path, None, None, None, 4)
    previous = _frames(tmp_path, 0, 1)
    frames = _frames(tmp_path, 1, 5)
    ds.writer.episode_buffer.update(size=5, cam=list(map(str, frames)))
    _run(ds, lambda: ds.clear_episode_buffer())
    assert ds.writer.episode_buffer['size'] == 0
    assert previous[0].exists()
    assert not any(path.exists() for path in frames)
