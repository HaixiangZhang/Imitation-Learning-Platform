"""旧相机名与动态库缺失的兼容用例，使用本地替身，不依赖 LeRobot。"""

import sys
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.data import dataset, quality
from ilbench.data.video import video_backend


@pytest.fixture(autouse=True)
def reset_backend():
    video_backend.cache_clear()
    yield
    video_backend.cache_clear()


def test_usable_torchcodec_is_preferred(monkeypatch):
    monkeypatch.setitem(sys.modules, 'torchcodec.decoders', SimpleNamespace(VideoDecoder=object))
    assert video_backend() == 'torchcodec'


@pytest.mark.parametrize('failure', [ImportError, RuntimeError, OSError])
def test_pyav_fallback_reaches_dataset_and_quality(monkeypatch, tmp_path, failure):
    class BrokenCodec:
        @property
        def VideoDecoder(self):
            raise failure('cannot load libtorchcodec')

    monkeypatch.setitem(sys.modules, 'torchcodec.decoders', BrokenCodec())
    monkeypatch.setattr(dataset, 'disable', lambda config: None)
    monkeypatch.setitem(sys.modules, 'lerobot.datasets.lerobot_dataset',
                        SimpleNamespace(LeRobotDataset=lambda repo, **kw: kw))
    config = load([f'dataset.root={tmp_path}'])
    assert dataset.dataset(config, episodes=[2]) == {
        'root': str(tmp_path), 'episodes': [2], 'video_backend': 'pyav',
    }
    calls = []

    def decode(path, timestamps, *, tolerance_s, backend):
        calls.append((path, timestamps, backend))
        return SimpleNamespace(shape=(1, 3, 480, 640))

    monkeypatch.setitem(sys.modules, 'lerobot.datasets.video_utils', SimpleNamespace(decode_video_frames=decode))
    meta = SimpleNamespace(video_keys=['observation.images.USB Camera'], get_video_file_path=lambda i, k: 'a.mp4')
    warnings = []
    quality._check_decoding(SimpleNamespace(root=tmp_path, meta=meta), {0: 10}, warnings)
    assert calls == [(tmp_path / 'a.mp4', [0.0], 'pyav')]
    assert not warnings


def test_bc_uses_dataset_camera_order_even_with_different_hardware(monkeypatch):
    from ilbench.policies.bc import trainer

    class Samples:
        hf_dataset = {"episode_index": [0, 1]}
        features = {
            'observation.images.USB Camera': {'dtype': 'video'},
            'observation.images.arm': {'dtype': 'image'},
        }

        def __getitem__(self, index):
            assert index == 1
            vector = SimpleNamespace(numel=lambda: 7)
            return {'observation.state': vector, 'action': vector}

    class ModelCreated(Exception):
        pass

    def capture(state, action, keys):
        assert state == action == 7
        assert keys == list(Samples.features)
        raise ModelCreated

    monkeypatch.setattr(trainer, 'dataset', lambda c: Samples())
    monkeypatch.setattr(trainer, 'split', lambda ds, c: {'train': [1]})
    monkeypatch.setattr(trainer, 'BC', capture)
    with pytest.raises(ModelCreated):
        trainer.train(load([]))
