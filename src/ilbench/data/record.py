import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from ..config import load, plain, wrap
from .. import hub
from .. import result
from ..hardware.dm_arm.feedback import check_joint_feedback
from ..hardware.dm_arm.params import (
    DEFAULT_PLUGIN,
    camera_devices,
    cli_value,
    follow_lead_limits,
    gripper_command_path,
    plugin_for,
    preflight_ports,
    safety_limits,
)

RECORDINGS_DIR = 'data/recordings'
MAX_DATASET_NAME = 64
DATASET_NAME_CHARS = re.compile(r'[A-Za-z0-9._-]+')


def validate_dataset_name(name) -> str:
    """校验 record.dataset_name：它只是 data/recordings 下的目录名，不是路径。"""
    text = str(name)
    problems = []
    if not 1 <= len(text) <= MAX_DATASET_NAME:
        problems.append(f'长度必须在 1-{MAX_DATASET_NAME} 之间，当前 {len(text)}')
    if '..' in text:
        problems.append("不能包含 '..'")
    if not DATASET_NAME_CHARS.fullmatch(text):
        problems.append('含非法字符')
    if problems:
        raise ValueError(
            f'record.dataset_name={text!r} 不合法：' + '；'.join(problems)
            + '。它只是 data/recordings 下的目录名，'
            f'只允许 1-{MAX_DATASET_NAME} 个字符且仅含 [A-Za-z0-9._-]'
            '（字母、数字、点、下划线、短横线），不能含 / \\ 空格或中文；'
            '需要完整路径请改用 dataset.root'
        )
    return text


def record_root(c) -> str | None:
    """采集写入的数据集根目录：填了 record.dataset_name 就是 data/recordings/<名称>，否则沿用 dataset.root。

    纯推导，不碰文件系统；两个参数互斥，保证只有一套根目录来源。
    """
    name = (c.get('record') or {}).get('dataset_name')
    declared = (c.get('dataset') or {}).get('root')
    if name in (None, ''):
        return str(declared) if declared else None
    name = validate_dataset_name(name)
    if declared:
        raise ValueError(
            f'record.dataset_name={name} 与 dataset.root={declared} 二选一：'
            '要么填 dataset_name（采集写入 data/recordings/<名称>），'
            '要么填 dataset.root（完整路径）。'
        )
    return f'{RECORDINGS_DIR}/{name}'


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


def _dm_follow(c) -> bool:
    return (c.teleop.mode in ('leader', 'hybrid') and c.robot.type == 'ilbench_dm_follower'
            and c.teleoperator.type == 'ilbench_dm_leader' and plugin_for(c) == DEFAULT_PLUGIN)


def _record_follow_args(c) -> dict:
    if not _dm_follow(c):
        return {}
    from ..hardware.dm_arm.feedback import LeaderReader
    from ..hardware.dm_arm.teleop import startup_limit

    gap, tolerance = startup_limit(c)
    reader = LeaderReader(c)
    return {
        'record_caps': follow_lead_limits(c), 'record_fps': float(c.record.fps),
        'startup_max_error_rad': gap, 'startup_tolerance_rad': tolerance,
        'leader_read_retries': reader.retries, 'leader_timeout_s': reader.timeout,
    }


def validate_record(c) -> None:
    if not c.robot.type or not c.teleoperator.type:
        raise ValueError('configure actual registered robot and teleoperator first')
    for key in ('fps', 'episodes', 'episode_time_s', 'reset_time_s'):
        if float(c.record[key]) <= 0:
            raise ValueError(f'record.{key} must be positive')
    # record_root 顺带校验 dataset_name 合法性以及它与 dataset.root 的互斥关系。
    record_root(c)
    if (c.get('teleop') or {}).get('mode') not in ('leader', 'hybrid', 'keyboard'):
        raise ValueError('无效的采集遥操作类型')
    camera_devices(c)
    _record_follow_args(c)
    if c.teleop.mode != 'leader':
        if (c.robot.type != 'ilbench_dm_follower' or plugin_for(c) != DEFAULT_PLUGIN
                or not safety_limits(c) or not gripper_command_path(c)):
            raise ValueError('键盘或混合采集需要 DM 从臂、安全限位和命令文件')
        if c.teleop.mode == 'hybrid' and c.teleoperator.type != 'ilbench_dm_leader':
            raise ValueError('混合采集需要 DM 主臂')
        for key in ('step', 'max_delta'):
            value = c.teleop[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'teleop.{key} 必须是有限正数')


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
    teleop_type = c.teleoperator.type
    if c.teleop.mode == 'keyboard':
        teleop_type = 'ilbench_dm_keyboard'
        teleop_args = {'step': c.teleop.step, 'max_delta': c.teleop.max_delta}
    else:
        teleop_args['keyboard_gripper'] = False
        teleop_args.update(_record_follow_args(c))
        if c.teleop.mode == 'hybrid':
            teleop_args['has_gripper'] = False
            teleop_args['gripper_step'] = min(c.teleop.step, c.teleop.max_delta, robot_args['max_delta'][-1])
    if path is not None:
        teleop_args['gripper_command_file'] = str(path)

    args = [
        sys.executable, '-m', 'lerobot.scripts.lerobot_record',
        f'--robot.type={c.robot.type}',
        f'--teleop.type={teleop_type}',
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
    root = record_root(c)
    if root is not None:
        args.append(f'--dataset.root={hub.local_path(root)}')
    return args


def main(argv=None):
    c = load(argv)
    hub.disable(c)
    validate_record(c)
    if c.teleop.mode == 'keyboard':
        preflight_ports(c, sides=('robot',))
    else:
        preflight_ports(c)
    missing = check_joint_feedback(c)
    if missing:
        raise ValueError(
            '以下关节无反馈：' + ', '.join(missing) + '。请检查 24V 电源、CAN 线、串口和电机 ID'
        )

    root = record_root(c)
    dataset_dir = hub.local_path(root) if root is not None else None
    resume = bool(c.record.get('resume'))
    if dataset_dir is not None:
        check_dataset_root(dataset_dir, resume)
        dataset_dir.parent.mkdir(parents=True, exist_ok=True)

    if _dm_follow(c):
        # LeRobot 会在 teleop.connect() 之前使能从臂并归零夹爪，必须提前只读核对主从姿态。
        from ..hardware.dm_arm.teleop import preflight_mapping
        from ..runtime.teleop_session import without_leader_gripper

        checked = without_leader_gripper(c) if c.teleop.mode == 'hybrid' else c
        print(f'[record] {preflight_mapping(checked)}', flush=True)

    path = gripper_command_path(c)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('open\n')

    started = time.time()
    args = build_record_args(c)
    folder = os.environ.pop('ILBENCH_RECORD_JOB', None)
    if folder:
        # 工作台在独立作业进程内直接调用同一 LeRobot 入口，设备只打开一次。
        from ..runtime.record_session import RecordSession

        code = RecordSession(Path(folder), c).run(args)
        if code:
            return code
    else:
        # 保留独立采集子进程，与 Studio 共用重录清理逻辑。
        subprocess.run([*args[:2], 'ilbench.runtime.record_retry', *args[3:]], check=True, env=hub.env(c))
    if dataset_dir is None:
        print('[record] record.dataset_name 与 dataset.root 都未配置，跳过本地数据检查')
        return 0

    extra = {'started_at': started, 'finished_at': time.time()}
    extra['duration_s'] = extra['finished_at'] - extra['started_at']
    return post_record(_effective_config(c), extra)


def _effective_config(c):
    """采集检查阶段用的配置视图：dataset_name 生效时把 dataset.root 对齐到实际写入目录。

    只构造副本，不改写加载出来的配置，也不写回 YAML；这样 quality/manifest/result
    记录的 dataset.root 就是本次真实落盘位置，不会出现两套根目录。
    """
    root = record_root(c)
    if root is None or (c.get('dataset') or {}).get('root'):
        return c
    shadow = wrap(plain(c))
    shadow['dataset']['root'] = root
    return shadow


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
    if found['split'] is not None and (output / 'split.json').is_file():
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
        print('[record] auto_inspect=false，已生成 quality.json、manifest.json 和 result.json，未生成数据划分')
        return 0
    return 0 if quality['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
