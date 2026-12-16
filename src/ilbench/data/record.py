import subprocess
import time
from pathlib import Path

from ..config import load
from .. import hub
from .. import result
from ..hardware.dm_arm.feedback import check_joint_feedback
from ..hardware.dm_arm.params import (
    camera_devices,
    cli_value,
    gripper_command_path,
    plugin_for,
    preflight_ports,
    safety_limits,
)


def dataset_ready(root) -> bool:
    return (root / 'meta' / 'info.json').is_file()


def check_dataset_root(root, resume: bool) -> None:
    """显式区分新采集与续录，避免误覆盖已有数据。"""
    ready = dataset_ready(root)
    if resume and not ready:
        raise ValueError(f'record.resume=true 但数据集不存在或缺少 meta/info.json: {root}')
    if not resume and ready:
        raise ValueError(
            f'数据集已存在: {root}。续录请设置 record.resume=true，'
            '或修改 dataset.root / dataset.repo_id 避免覆盖。'
        )


def validate_record(c) -> None:
    if not c.robot.type or not c.teleoperator.type:
        raise ValueError('configure actual registered robot and teleoperator first')
    for key in ('fps', 'episodes', 'episode_time_s', 'reset_time_s'):
        if float(c.record[key]) <= 0:
            raise ValueError(f'record.{key} must be positive')


def build_record_args(c) -> list[str]:
    robot_args = dict(c.robot.args)
    teleop_args = dict(c.teleoperator.args)
    cameras = camera_devices(c)
    if cameras:
        robot_args.pop('cameras', None)
        robot_args['cameras'] = cameras
    robot_args.update(safety_limits(c))

    path = gripper_command_path(c)
    # lerobot-record 自带键盘监听，采集时统一关闭主臂键盘夹爪，避免抢占按键。
    teleop_args['keyboard_gripper'] = False
    if path is not None:
        teleop_args['gripper_command_file'] = str(path)

    args = [
        'lerobot-record',
        f'--robot.type={c.robot.type}',
        f'--teleop.type={c.teleoperator.type}',
        f'--dataset.repo_id={c.dataset.repo_id}',
        f'--dataset.fps={c.record.fps}',
        f'--dataset.num_episodes={c.record.episodes}',
        f'--dataset.episode_time_s={c.record.episode_time_s}',
        f'--dataset.reset_time_s={c.record.reset_time_s}',
        f'--dataset.single_task={c.task.instruction}',
        '--dataset.push_to_hub=false',
    ]
    if bool(c.record.get('resume')):
        args.append('--resume=true')
    plugin = plugin_for(c)
    if plugin:
        args.append(f'--robot.discover_packages_path={plugin}')
    for prefix, values in (('robot', robot_args), ('teleop', teleop_args)):
        args.extend(f'--{prefix}.{key}={cli_value(value)}' for key, value in values.items())
    if c.dataset.root:
        args.append(f'--dataset.root={hub.local_path(c.dataset.root)}')
    return args


def main(argv=None):
    c = load(argv)
    hub.disable(c)
    validate_record(c)
    preflight_ports(c)
    missing = check_joint_feedback(c)
    if missing:
        raise ValueError(
            '以下关节无反馈：' + ', '.join(missing) + '。请检查 24V 电源、CAN 线、串口和电机 ID'
        )

    root = hub.local_path(c.dataset.root) if c.dataset.root else None
    resume = bool(c.record.get('resume'))
    if root is not None:
        check_dataset_root(root, resume)
        root.parent.mkdir(parents=True, exist_ok=True)

    path = gripper_command_path(c)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('open\n')

    started = time.time()
    subprocess.run(build_record_args(c), check=True, env=hub.env(c))
    if root is None:
        print('[record] dataset.root 未配置，跳过本地数据检查')
        return 0

    extra = {'started_at': started, 'finished_at': time.time()}
    extra['duration_s'] = extra['finished_at'] - extra['started_at']
    return post_record(c, extra)


def post_record(c, extra: dict) -> int:
    from .inspect import inspect_dataset

    auto = bool(c.record.get('auto_inspect'))
    try:
        found = inspect_dataset(c, extra=extra, with_split=auto)
    except Exception as exc:
        print(f'[record] 采集后检查失败：{exc}')
        result.failed(c, 'record', exc)
        return 1

    quality = found['quality']
    print(f"[record] 质量检查：{'通过' if quality['ok'] else '未通过'}")
    for item in quality['errors']:
        print(f'  [error] {item}')
    for item in quality['warnings']:
        print(f'  [warn] {item}')
    if found.get('split_error'):
        print(f"  [warn] 数据划分未生成：{found['split_error']}")
    print(f"[record] 检查产物：{found['output']}")

    output = Path(found['output'])
    artifacts = [
        result.artifact('quality', output / 'quality.json'),
        result.artifact('manifest', output / 'manifest.json'),
    ]
    if (output / 'split.json').is_file():
        artifacts.append(result.artifact('split', output / 'split.json'))
    result.write(
        c,
        result.payload(
            'record',
            'success' if quality['ok'] else 'failed',
            f"采集 {quality['episodes']['count']} 集，"
            f"{'质量检查通过' if quality['ok'] else '质量检查未通过'}",
            metrics={
                'episodes': quality['episodes']['count'],
                'duration_s': round(float(extra.get('duration_s') or 0), 3),
            },
            artifacts=artifacts,
            quality=result.quality_field(quality),
            dataset=result.dataset_field(c, found['fingerprint']),
            split=found['split'],
        ),
    )
    if not auto:
        print('[record] auto_inspect=false，仅生成 manifest.json')
        return 0
    return 0 if quality['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
