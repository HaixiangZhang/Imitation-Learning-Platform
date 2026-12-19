"""record.dataset_name：数据集输出目录名的推导、校验与 lerobot-record 参数。"""

import pytest

from ilbench import hub
from ilbench.config import load, wrap
from ilbench.data.record import build_record_args, record_root, validate_record


def fake_config(name=None, root=None):
    return wrap(
        {
            'robot': {'type': 'ilbench_dm_follower'},
            'teleoperator': {'type': 'ilbench_dm_leader'},
            'record': {
                'dataset_name': name,
                'fps': 30,
                'episodes': 1,
                'episode_time_s': 1,
                'reset_time_s': 1,
            },
            'dataset': {'root': root},
        }
    )


def test_dataset_name_maps_to_recordings_dir():
    assert record_root(fake_config(name='pick_place_v2')) == 'data/recordings/pick_place_v2'


def test_dataset_name_is_a_directory_name_only():
    # 返回值是相对配置值，不做任何路径解析，便于单测
    assert record_root(fake_config(name='a.b-c_1')) == 'data/recordings/a.b-c_1'


def test_empty_dataset_name_falls_back_to_dataset_root():
    assert record_root(fake_config(root='data/recordings/pick_place')) == 'data/recordings/pick_place'
    assert (
        record_root(fake_config(name='', root='data/recordings/pick_place'))
        == 'data/recordings/pick_place'
    )


def test_absolute_dataset_root_is_returned_as_is(tmp_path):
    assert record_root(fake_config(root=str(tmp_path / 'ds'))) == str(tmp_path / 'ds')


def test_record_root_is_none_without_any_dataset_location():
    assert record_root(fake_config()) is None
    assert record_root(fake_config(name='')) is None


@pytest.mark.parametrize(
    'name',
    ['with space', '相机', '../escape', 'a/b', 'a\\b', '..', '.' * 3, 'x' * 65, 'name\n'],
)
def test_invalid_dataset_name_is_rejected(name):
    with pytest.raises(ValueError, match=r'\[A-Za-z0-9\._-\]'):
        record_root(fake_config(name=name))


def test_long_dataset_name_is_rejected():
    with pytest.raises(ValueError, match='1-64'):
        record_root(fake_config(name='x' * 65))
    assert record_root(fake_config(name='x' * 64)) == f'data/recordings/{"x" * 64}'


def test_dataset_name_and_dataset_root_are_mutually_exclusive(tmp_path):
    config = fake_config(name='pick_place_v2', root=str(tmp_path / 'ds'))
    with pytest.raises(ValueError, match='二选一'):
        record_root(config)
    # main() 在拉起 lerobot-record 前先走 validate_record，冲突必须在启动阶段就报出来
    with pytest.raises(ValueError, match='二选一'):
        validate_record(config)


def test_build_record_args_writes_into_recordings_dir():
    args = build_record_args(load(['record.dataset_name=pick_place_v2', 'dataset.root=null']))
    root = next(arg for arg in args if arg.startswith('--dataset.root='))
    assert root == f'--dataset.root={hub.local_path("data/recordings/pick_place_v2")}'
    assert root.endswith('data/recordings/pick_place_v2')


def test_build_record_args_keeps_dataset_root_behaviour(tmp_path):
    root = tmp_path / 'dataset'
    args = build_record_args(load([f'dataset.root={root}']))
    assert f'--dataset.root={root}' in args
    assert record_root(load([f'dataset.root={root}'])) == str(root)


def test_build_record_args_uses_default_dataset_root():
    # 不填 dataset_name 时与改动前完全一致：仍然是 dataset.root 解析后的绝对路径
    args = build_record_args(load([]))
    assert f'--dataset.root={hub.local_path("data/recordings/pick_place")}' in args


def test_build_record_args_omits_root_when_unset():
    args = build_record_args(load(['dataset.root=null']))
    assert not any(arg.startswith('--dataset.root=') for arg in args)
    assert record_root(load(['dataset.root=null'])) is None


def test_record_modes_use_current_python_and_isolate_leader(monkeypatch):
    import sys

    monkeypatch.setenv('PATH', '')
    keyboard = build_record_args(load(['teleop.mode=keyboard']))
    assert keyboard[:3] == [sys.executable, '-m', 'lerobot.scripts.lerobot_record']
    assert '--teleop.type=ilbench_dm_keyboard' in keyboard
    assert not any(arg.startswith(('--teleop.port=', '--teleop.direction=')) for arg in keyboard)
    assert '--dataset.push_to_hub=false' in keyboard
    hybrid = build_record_args(load(['teleop.mode=hybrid', 'teleoperator.args.has_gripper=true']))
    assert '--teleop.has_gripper=false' in hybrid
    assert '--teleop.gripper_step=0.1' in hybrid
    with pytest.raises(ValueError, match='遥操作类型'):
        validate_record(load(['teleop.mode=unknown']))
