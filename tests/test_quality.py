import json

import numpy as np

from conftest import camera_key
from ilbench.config import load
from ilbench.data import quality
from ilbench.data.inspect import inspect_dataset

CAMERA_KEY = camera_key()


class FakeMeta:
    fps = 30
    video_keys: list[str] = []
    episodes = [
        {"episode_index": 0, "length": 4},
        {"episode_index": 1, "length": 4},
    ]


class FakeDataset:
    fps = 30
    meta = FakeMeta()
    features = {
        "observation.state": {"dtype": "float32", "shape": [7]},
        "action": {"dtype": "float32", "shape": [7]},
        CAMERA_KEY: {"dtype": "video", "shape": [480, 640, 3]},
    }

    def __init__(self, root, action=None):
        self.root = root
        frames = 8
        self.hf_dataset = {
            "episode_index": np.array([0] * 4 + [1] * 4),
            "timestamp": np.array([0, 1 / 30, 2 / 30, 3 / 30] * 2),
            "action": np.zeros((frames, 7)) if action is None else action,
            "observation.state": np.zeros((frames, 7)),
        }


def make_config(tmp_path, *overrides):
    return load(
        [f"logging.output={tmp_path}", "record.quality.min_episode_frames=4", *overrides]
    )


def test_quality_report_passes_for_clean_dataset(tmp_path):
    root = tmp_path / "dataset"
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "info.json").write_text(json.dumps({"fps": 30}))

    report = quality.report(make_config(tmp_path), FakeDataset(root))
    assert report["ok"] is True
    assert report["episodes"]["count"] == 2
    assert report["fps"]["dataset"] == 30
    assert report["fingerprint"]


def test_quality_uses_recorded_camera_names_and_order_without_changing_devices(tmp_path):
    config = make_config(tmp_path)
    original = json.dumps(config.camera)
    ds = FakeDataset(tmp_path)
    ds.features = {
        "observation.images.USB Camera": {"dtype": "video", "info": {"video.fps": 30}},
        "observation.state": {"dtype": "float32"},
        "observation.images.aux": {"dtype": "image"},
    }
    report = quality.report(config, ds)
    assert report["ok"] and not report["warnings"]
    assert report["camera_keys"] == ["observation.images.USB Camera", "observation.images.aux"]
    assert report["fps"]["cameras"] == {"USB Camera": 30, "aux": 30}
    assert quality.manifest(config, report)["dataset"]["camera_keys"] == report["camera_keys"]
    assert json.dumps(config.camera) == original


def test_quality_rejects_missing_visual_features_even_when_name_matches(tmp_path):
    ds = FakeDataset(tmp_path)
    ds.features = {CAMERA_KEY: {"dtype": "float32"}}
    report = quality.report(make_config(tmp_path), ds)
    assert not report["ok"]
    assert any("缺少相机" in error for error in report["errors"])


def test_quality_report_flags_short_episode_and_nan(tmp_path):
    root = tmp_path / "dataset"
    (root / "meta").mkdir(parents=True)
    action = np.zeros((8, 7))
    action[0, 0] = np.nan

    report = quality.report(
        make_config(tmp_path, "record.quality.min_episode_frames=5"),
        FakeDataset(root, action=action),
    )
    assert report["ok"] is False
    assert report["episodes"]["bad"] == [0, 1]
    assert any("NaN" in item for item in report["errors"])


def test_quality_report_flags_out_of_range_action(tmp_path):
    root = tmp_path / "dataset"
    (root / "meta").mkdir(parents=True)
    action = np.zeros((8, 7))
    action[2, 3] = 99.0

    report = quality.report(
        make_config(tmp_path, "record.quality.max_action_abs=10.0"),
        FakeDataset(root, action=action),
    )
    assert report["ok"] is False
    assert any("max_action_abs" in item for item in report["errors"])


def test_fingerprint_changes_with_meta(tmp_path):
    root = tmp_path / "dataset"
    meta = root / "meta"
    meta.mkdir(parents=True)
    (meta / "info.json").write_text("{}")
    first = quality.fingerprint(root)
    (meta / "info.json").write_text('{"total_episodes": 1}')
    assert quality.fingerprint(root) != first


def test_inspect_writes_quality_split_and_manifest(tmp_path, monkeypatch):
    root = tmp_path / "dataset"
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "info.json").write_text("{}")
    monkeypatch.setattr(
        "ilbench.data.inspect.split",
        lambda ds, c: {"train": [0], "val": [1], "test": [1]},
    )

    from ilbench.data import history
    monkeypatch.setattr('ilbench.paths.VAR_DIR', tmp_path / 'var')
    result = inspect_dataset(
        make_config(tmp_path),
        ds=FakeDataset(root),
        extra={"operator": "tester"},
    )

    output = tmp_path
    assert (output / "quality.json").is_file()
    assert (output / "split.json").is_file()
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["dataset"]["fingerprint"] == result["fingerprint"]
    assert manifest["split"]["train"] == [0]
    assert manifest["quality"]["ok"] is True
    assert result["split_error"] is None
    assert history.available() == [str(root)]


def test_inspect_keeps_quality_when_split_fails(tmp_path, monkeypatch):
    root = tmp_path / "dataset"
    (root / "meta").mkdir(parents=True)

    monkeypatch.setattr('ilbench.paths.VAR_DIR', tmp_path / 'var')

    def broken(ds, c):
        raise ValueError("not enough episodes for split")

    monkeypatch.setattr("ilbench.data.inspect.split", broken)
    result = inspect_dataset(make_config(tmp_path), ds=FakeDataset(root))

    assert result["split"] is None
    assert result["split_error"] == "not enough episodes for split"
    assert any("数据划分未生成" in item for item in result["quality"]["warnings"])
    assert json.loads((tmp_path / "manifest.json").read_text())["split"] is None


def test_manifest_contains_episode_metadata(tmp_path):
    config = make_config(
        tmp_path,
        "record.operator=alice",
        "record.scene=desk",
        "record.notes=first batch",
    )
    root = tmp_path / "dataset"
    report = quality.report(config, FakeDataset(root))
    manifest = quality.manifest(config, report, {"duration_s": 12.5})
    assert manifest["record"]["operator"] == "alice"
    assert manifest["record"]["scene"] == "desk"
    assert manifest["record"]["notes"] == "first batch"
    assert manifest["duration_s"] == 12.5
