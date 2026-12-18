"""遥操作会话注册表：整个服务进程共用一个会话。

路由只通过 ``get_session()`` 取会话，测试可以直接 monkeypatch 它换成 fake 会话。
"""

from __future__ import annotations

from ...runtime.teleop_session import TeleopSession, without_leader_gripper

_session = TeleopSession()


def get_session() -> TeleopSession:
    return _session


def diagnose(mode: str) -> dict:
    """Independently report both buses without entering motor configuration."""
    from ...config import load
    from ...hardware.dm_arm.params import preflight_ports

    config = load([])
    if mode == 'hybrid':
        config = without_leader_gripper(config)
    from ...hardware.dm_arm import teleop
    from ...hardware.dm_arm.params import safety_limits

    checks = []
    for side, label in [('robot', '从臂'), ('teleoperator', '主臂')]:
        if side == 'teleoperator' and mode == 'keyboard':
            continue
        args = config[side]['args']
        prefix = f"{label} {args.get('port')} @ {args.get('baudrate')}"
        try:
            preflight_ports(config, sides=(side,))
            if side == 'robot':
                from ...hardware.dm_arm.feedback import check_joint_feedback

                missing = check_joint_feedback(config)
                if missing:
                    raise RuntimeError('无反馈：' + ', '.join(missing))
                if mode != 'keyboard':
                    actual = teleop.read_follower_angles(config)
            else:
                mapped = teleop.read_mapped_angles(config)
        except Exception as exc:
            checks.append({'ok': False, 'message': f'{prefix} 检查失败，请核对接线、供电和串口：{exc}'})
        else:
            checks.append({'ok': True, 'message': f'{prefix} 全部关节有反馈'})
    if mode != 'keyboard' and all(item['ok'] for item in checks):
        try:
            message = teleop.check_alignment(mapped, actual, safety_limits(config), teleop.startup_limit(config))
        except ValueError as exc:
            checks.append({'ok': False, 'message': str(exc)})
        else:
            checks.append({'ok': True, 'message': message})
    return {'ok': all(item['ok'] for item in checks), 'checks': checks}


_SETTING_KEYS = {
    'teleoperator.freq', 'safety.follow_max_lead_rad',
    *('teleop.' + key for key in (
        'step', 'max_delta', 'startup_max_error_rad',
        'leader_read_retries', 'leader_timeout_s', 'hold_feedback_timeout_s',
        'hold_gripper_tolerance', 'return_speed_rad_s', 'return_tolerance_rad',
        'return_timeout_s', 'return_stall_s', 'return_settle_frames', 'return_settle_speed_rad_s',
    )),
}


def settings(revision: str | None = None, changes: dict | None = None) -> dict:
    """只编辑数值参数，保留设备标定、注释和配置中心的冲突检查。"""
    import hashlib
    import math

    import yaml

    from ...config import load, wrap
    from ...hardware.dm_arm.feedback import LeaderReader
    from ...hardware.dm_arm.teleop import validate_hold_config
    from ..api.schemas import ConfigSaveFile
    from . import config_editor_service as editor

    workspace = editor.workspace('bc')
    params = {p['path']: p for p in workspace['params'] if p['path'] in _SETTING_KEYS}
    if params.keys() != _SETTING_KEYS:
        raise ValueError('遥操作参数不完整，请检查 teleop、teleoperator 和 safety 配置组')
    paths = {p['file'] for p in params.values()}
    files = {f['path']: f for f in workspace['files'] if f['path'] in paths}
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update((path + files[path]['hash']).encode())
    if changes is None:
        return {'revision': digest.hexdigest(), 'values': {k: p['value'] for k, p in params.items()}}
    if revision != digest.hexdigest():
        raise editor.ConfigConflict(sorted(paths))
    drafts = {}
    for key, value in changes.items():
        if key not in params or not params[key]['editable']:
            raise ValueError(f'不可修改的遥操作参数：{key}')
        if not math.isfinite(value) or (key in ('teleop.step', 'teleop.max_delta') and value <= 0):
            raise ValueError(f'{key} 必须为有限正数')
        param = params[key]
        path = param['file']
        content = drafts.get(path, files[path]['content'])
        drafts[path] = editor.patch(path, param['local_path'], value, content)['content']
    # 按运行时的 PyYAML 类型校验，配置编辑器使用的 ruamel 数值带有格式信息。
    config = load([], config_dir=editor.CONFIG_DIR)
    for path, content in drafts.items():
        group = path.split('/')[1]
        config[group] = wrap(yaml.safe_load(content))
    LeaderReader(config)
    validate_hold_config(config)
    editor.save(workspace['policy'], [
        ConfigSaveFile(path=path, hash=files[path]['hash'], content=content)
        for path, content in drafts.items()
    ])
    return settings()
