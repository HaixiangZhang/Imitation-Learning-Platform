"""机械臂参数的共享读取、校验与版本化保存。"""

HOMING_KEYS = frozenset('teleop.' + name for name in (
    'hold_feedback_timeout_s', 'hold_gripper_tolerance', 'return_speed_rad_s', 'return_tolerance_rad',
    'return_timeout_s', 'return_stall_s', 'return_settle_frames', 'return_settle_speed_rad_s',
))

_SETTING_KEYS = {
    *HOMING_KEYS,
    'teleoperator.freq', 'safety.follow_max_lead_rad',
    *('teleop.' + key for key in (
        'step', 'max_delta', 'startup_max_error_rad',
        'leader_read_retries', 'leader_timeout_s',
    )),
}


def settings(revision: str | None = None, changes: dict | None = None) -> dict:
    """只编辑数值参数，保留设备标定、注释和配置中心的冲突检查。"""
    import hashlib
    import math

    from ...config import wrap
    from ...hardware.dm_arm.feedback import LeaderReader
    from ...hardware.dm_arm.homing import validate_hold_config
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
    # 通过配置中心组合跨文件更改，和运行时使用相同的 teleop.* 路径。
    config = wrap(editor.preview(workspace['policy'], drafts)['config'])
    LeaderReader(config)
    validate_hold_config(config)
    editor.save(workspace['policy'], [
        ConfigSaveFile(path=path, hash=files[path]['hash'], content=content)
        for path, content in drafts.items()
    ])
    return settings()


def homing_settings(revision=None, changes=None):
    if changes is not None and not changes.keys() <= HOMING_KEYS:
        raise ValueError('仅允许修改保持与回零参数')
    result = settings(revision, changes)
    return {'revision': result['revision'], 'values': {
        key: value for key, value in result['values'].items() if key in HOMING_KEYS
    }}
