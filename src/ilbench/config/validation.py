"""纯配置跨字段校验：只读配置结构，不探测串口、相机等设备节点。

``loader.validate``、配置中心 preview/save 和 ``/api/validate`` 共用这里的入口，
错误的配置在加载阶段就报出，而不是等到采集或推流时才失败。
"""

from __future__ import annotations

import math

from ..hardware.dm_arm.params import ACTION_DIM, DEFAULT_PLUGIN, DM_ROBOT_TYPES, DM_TELEOP_TYPES

IMAGE_PREFIX = 'observation.images.'
SAFETY_KEYS = ('lower', 'upper', 'max_delta')


class ConfigValidationError(ValueError):
    """配置跨字段校验失败；``errors`` 为结构化列表，``str()`` 为人类可读摘要。"""

    def __init__(self, errors: list[dict]):
        self.errors = list(errors)
        super().__init__('; '.join(error['message'] for error in self.errors))


def _issue(path: str, value, expected, message: str) -> dict:
    return {'path': path, 'value': value, 'expected': expected, 'message': message}


def is_dm(config) -> bool:
    """robot/teleoperator 是否走 DM 驱动，与 ``params.plugin_for`` 的判定保持一致。"""
    robot = config.get('robot') or {}
    teleop = config.get('teleoperator') or {}
    if DEFAULT_PLUGIN in {robot.get('plugin'), teleop.get('plugin')}:
        return True
    return robot.get('type') in DM_ROBOT_TYPES or teleop.get('type') in DM_TELEOP_TYPES


def collect_errors(config) -> list[dict]:
    """收集所有跨字段错误，不抛异常；供需要结构化 errors 的接口使用。"""
    errors: list[dict] = []
    for check in (_policy, _remote_sequence, _training, _plugins, _camera, _ports, _safety, _teleop_tolerances, _dataset_split):
        errors.extend(check(config))
    return errors


def _remote_sequence(config) -> list[dict]:
    remote = config.get('remote') or {}
    if not isinstance(remote, dict):
        return [_issue('remote', None, 'mapping', 'remote 必须为配置对象')]
    issues = []
    if type(remote.get('async_enabled', False)) is not bool:
        issues.append(_issue('remote.async_enabled', remote['async_enabled'], 'boolean', '异步开关必须为布尔值'))
    for key, minimum in [('control_hz', 1), ('chunk_size', 2)]:
        if key in remote or remote.get('async_enabled'):
            value = remote.get(key)
            if type(value) is not int or not minimum <= value <= 50:
                issues.append(_issue(f'remote.{key}', value, f'{minimum}..50',
                                     f'remote.{key} 必须为 {minimum} 到 50 的整数'))
    return issues


def validate_cross_fields(config) -> None:
    errors = collect_errors(config)
    if errors:
        raise ConfigValidationError(errors)


def validate_training(config: dict) -> None:
    """供选卡和命令构造复核，避免配置加载后改动绕过约束。"""
    errors = _training(config)
    if errors:
        raise ConfigValidationError(errors)


def _training(config) -> list[dict]:
    train = config.get('train')
    if not isinstance(train, dict):
        return []
    issues = []
    count = train.get('gpu_count', 1)
    batch = train.get('batch_size')
    sharded = train.get('model_sharding', False)
    if type(sharded) is not bool:
        issues.append(_issue('train.model_sharding', sharded, 'boolean', '模型分片开关必须为布尔值'))
    elif sharded:
        policy = config.get('policy')
        if (not isinstance(policy, dict) or policy.get('name') != 'smolvla'
                or policy.get('native_type') != 'smolvla' or policy.get('plugin') != 'ilbench.policies.smolvla:Plugin'):
            issues.append(_issue('train.model_sharding', True, 'smolvla', '模型分片仅支持内置 SmolVLA 策略'))
        backend = config.get('backend')
        if not isinstance(backend, dict) or backend.get('train_command') != 'lerobot-train':
            issues.append(_issue('backend.train_command', None, 'lerobot-train', '模型分片仅支持内置 lerobot-train 入口'))
        if count != 2:
            issues.append(_issue('train.gpu_count', count, 2, '模型分片需要恰好两张 GPU'))
        if type(batch) is not int or batch < 1:
            issues.append(_issue('train.batch_size', batch, 'integer >= 1', '模型分片的全局批大小必须为正整数'))
        if train.get('resume') is not None:
            issues.append(_issue('train.resume', None, 'null', '模型分片仅支持新训练，请清空续训路径'))
        if train.get('extra') != {}:
            issues.append(_issue('train.extra', None, '{}', '模型分片不支持高级覆盖，请清空 train.extra'))
    if type(count) is not int or count < 1:
        issues.append(_issue('train.gpu_count', count, 'integer >= 1', 'GPU 数量必须为正整数'))
    elif count > 1:
        if train.get('device') != 'cuda':
            issues.append(_issue('train.device', train.get('device'), 'cuda', '多卡训练需要选择 cuda'))
        if not sharded and (type(batch) is not int or batch < count or batch % count):
            issues.append(_issue('train.batch_size', batch, f'multiple of {count}', '全局批大小必须为 GPU 数量的正整数倍'))
    if 'distill_teacher' in train or 'distill_weight' in train:
        teacher = train.get('distill_teacher')
        weight = train.get('distill_weight', 0.5)
        policy = config.get('policy')
        if isinstance(policy, dict) and policy.get('name') and policy['name'] != 'bc':
            issues.append(_issue('train.distill_teacher', None, 'bc', '动作蒸馏目前仅支持 BC 策略'))
        if teacher is not None and (not isinstance(teacher, str) or not teacher.strip() or not teacher.endswith('.pt')):
            issues.append(_issue('train.distill_teacher', None, '*.pt', '教师权重需为本地 BC .pt 文件或 null'))
        if type(weight) not in (float, int) or not 0 < weight <= 1:
            issues.append(_issue('train.distill_weight', str(weight), '(0, 1]', '蒸馏权重必须大于 0 且不超过 1'))
    return issues


def _dataset_split(config) -> list[dict]:
    dataset = config.get('dataset')
    if not isinstance(dataset, dict) or dataset.get('split_file'):
        return []
    fractions = [dataset.get(k) for k in ('train_fraction', 'val_fraction')]
    if not all(type(x) in (float, int) and 0 < x < 1 for x in fractions) or sum(fractions) >= 1:
        return [_issue('dataset.train_fraction', str(fractions), '0 < train + val < 1',
                       '训练和验证比例必须均大于 0，且合计小于 1，剩余部分用于测试')]
    return []


def _policy(config) -> list[dict]:
    policy = config.get('policy')
    if isinstance(policy, dict) and policy.get('name'):
        return []
    return [
        _issue(
            'policy',
            policy,
            "configs/policy/<name>.yaml with a non-empty 'name'",
            f"policy={policy!r}, expected a policy group loaded from configs/policy/<name>.yaml with a non-empty 'name'",
        )
    ]


def _plugins(config) -> list[dict]:
    robot = config.get('robot') or {}
    teleop = config.get('teleoperator') or {}
    robot_plugin, teleop_plugin = robot.get('plugin'), teleop.get('plugin')
    if robot_plugin and teleop_plugin and robot_plugin != teleop_plugin:
        return [
            _issue(
                'teleoperator.plugin',
                teleop_plugin,
                f"same as robot.plugin={robot_plugin}",
                f"teleoperator.plugin={teleop_plugin}, expected same as robot.plugin={robot_plugin}",
            )
        ]
    return []


def _camera(config) -> list[dict]:
    camera = config.get('camera')
    if not isinstance(camera, dict):
        return []
    devices = camera.get('devices') or {}
    if not isinstance(devices, dict):
        return [
            _issue(
                'camera.devices',
                devices,
                'mapping of camera name -> device settings',
                f'camera.devices={devices!r}, expected a mapping of camera name -> device settings',
            )
        ]

    errors = []
    names = {
        str(key)[len(IMAGE_PREFIX):]
        for key in camera.get('keys') or []
        if str(key).startswith(IMAGE_PREFIX)
    }
    if devices and set(devices) != names:
        errors.append(
            _issue(
                'camera.devices',
                sorted(devices),
                f"names {sorted(names)}",
                f"camera.devices={sorted(devices)}, expected names matching camera.keys without '{IMAGE_PREFIX}' prefix={sorted(names)}",
            )
        )

    fps = (config.get('record') or {}).get('fps')
    if fps is not None:
        if camera.get('fps') is not None and float(camera['fps']) != float(fps):
            errors.append(
                _issue(
                    'camera.fps',
                    camera['fps'],
                    f'record.fps={fps}',
                    f"camera.fps={camera['fps']}, expected record.fps={fps}",
                )
            )
        for name, device in devices.items():
            value = device.get('fps') if isinstance(device, dict) else None
            if value is not None and float(value) != float(fps):
                errors.append(
                    _issue(
                        f'camera.devices.{name}.fps',
                        value,
                        f'record.fps={fps}',
                        f"camera.devices.{name}.fps={value}, expected record.fps={fps}",
                    )
                )
    return errors


def _ports(config) -> list[dict]:
    ports = {}
    for label in ('robot', 'teleoperator'):
        args = (config.get(label) or {}).get('args') or {}
        port = args.get('port') if isinstance(args, dict) else None
        if port:
            ports[label] = str(port)
    if len(ports) == 2 and ports['robot'] == ports['teleoperator']:
        return [
            _issue(
                'teleoperator.args.port',
                ports['teleoperator'],
                f"a serial port different from robot.args.port={ports['robot']}",
                f"teleoperator.args.port={ports['teleoperator']}, expected a different serial port than robot.args.port={ports['robot']}",
            )
        ]
    return []


def _safety(config) -> list[dict]:
    safety = config.get('safety')
    if not isinstance(safety, dict):
        return []
    limits = {}
    for key in SAFETY_KEYS:
        value = safety.get(key)
        if value is None:
            value = []
        if not isinstance(value, list):
            return [
                _issue(
                    f'safety.{key}',
                    value,
                    'list of numbers',
                    f"safety.{key}={value!r}, expected a list of numbers",
                )
            ]
        limits[key] = value
    if not any(limits.values()):
        return []

    dm = is_dm(config)
    expected = ACTION_DIM if dm else max(len(value) for value in limits.values())
    expected_text = (
        f'{expected} values (6 joints + gripper)'
        if dm
        else f'{expected} values (same as the other safety lists)'
    )
    errors = []
    for key in SAFETY_KEYS:
        size = len(limits[key])
        if size != expected:
            errors.append(
                _issue(
                    f'safety.{key}',
                    limits[key],
                    expected_text,
                    f"safety.{key} has {size} values, expected {expected_text}",
                )
            )
    return errors


def _teleop_tolerances(config) -> list[dict]:
    if not is_dm(config) or 'teleop' not in config:
        return []
    group = config['teleop']
    errors = []
    for key in ('startup_tolerance_rad', 'hold_joint_tolerance_rad'):
        value = group.get(key) if isinstance(group, dict) else None
        if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
            if value > 0 or (key == 'startup_tolerance_rad' and value == 0):
                continue
        expected = '非负有限数' if key == 'startup_tolerance_rad' else '有限正数'
        errors.append(_issue(f'teleop.{key}', repr(value), expected, f'teleop.{key} 必须是{expected}（rad）'))
    return errors
