"""采集前预检：只读检查串口、相机节点和关节反馈，不下发任何动作。

以磁盘配置为基线，把请求里的 ``config`` 深度合并后校验，不写盘。单项检查失败
只把该项标成 ``ok=false``，不让整个接口 500；配置本身非法才返回 400。
"""

from __future__ import annotations

from pathlib import Path

from ...config import load, plain, wrap
from ...config.loader import validate
from ...hardware.dm_arm.feedback import check_joint_feedback
from ...hardware.dm_arm.params import DEFAULT_PLUGIN, camera_devices, plugin_for, preflight_ports

FEEDBACK_HINT = '请检查 24V 电源、CAN 线、串口和电机 ID'


def _merge(base: dict, patch: dict) -> dict:
    result = dict(base)
    for key, value in patch.items():
        current = result.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            result[key] = _merge(current, value)
        else:
            result[key] = value
    return result


def _expand(patch: dict) -> dict:
    """把点路径覆盖键展开成嵌套映射。

    `/api/validate` 和 CLI 的覆盖键都是 `camera.devices` 这种点路径，前端表单也是
    同样格式；这里同时接受已经嵌套好的映射，保证两种调用方式都能生效。
    """
    expanded: dict = {}
    for key, value in patch.items():
        if '.' not in key:
            expanded[key] = value
            continue
        node = expanded
        for part in key.lstrip('+').split('.')[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[key.lstrip('+').split('.')[-1]] = value
    return expanded


def _check(name: str, ok: bool, message: str, missing: list[str] | None = None) -> dict:
    item = {'name': name, 'ok': ok, 'message': message}
    if missing:
        item['missing'] = list(missing)
    return item


def _ports(config) -> list[str]:
    ports = []
    for label in (('robot',) if config.teleop.mode == 'keyboard' else ('robot', 'teleoperator')):
        group = config.get(label) or {}
        port = (group.get('args') or {}).get('port')
        if port:
            ports.append(f'{label}={port}')
    return ports


def _device_exists(device: dict) -> bool | None:
    """只判断节点是否存在，不打开相机；索引相机无法只读校验，返回 None。"""
    raw = device.get('index_or_path')
    if raw is None or str(raw).strip() == '':
        return False
    text = str(raw).strip()
    if text.startswith('/'):
        return Path(text).exists()
    if text.isdigit():
        return None
    return Path(text).expanduser().exists()


def _serial(config) -> dict:
    if plugin_for(config) != DEFAULT_PLUGIN:
        return _check('serial', True, '非 DM 硬件，串口预检由 LeRobot 自行校验')
    try:
        if config.teleop.mode == 'keyboard':
            preflight_ports(config, sides=('robot',))
        else:
            preflight_ports(config)
    except Exception as exc:
        return _check('serial', False, str(exc))
    ports = _ports(config)
    return _check('serial', True, f'串口可用：{", ".join(ports)}' if ports else '未配置串口')


def _cameras(config) -> dict:
    try:
        devices = camera_devices(config)
    except Exception as exc:
        return _check('cameras', False, str(exc))
    if not devices:
        return _check('cameras', True, '未配置相机，采集只记录关节数据')

    missing = []
    for name, device in devices.items():
        exists = _device_exists(device)
        if exists is False:
            missing.append(f'{name}={device.get("index_or_path")}')
    if missing:
        return _check(
            'cameras',
            False,
            '以下相机节点不存在：' + ', '.join(missing) + '。请检查 USB 连接或 /dev/video* 编号',
            missing,
        )
    indexes = [name for name, device in devices.items() if _device_exists(device) is None]
    message = f'{len(devices)} 个相机已配置：{", ".join(devices)}'
    if indexes:
        message += f'；索引相机 {", ".join(indexes)} 需要打开设备才能确认'
    return _check('cameras', True, message)


def _joints(config) -> dict:
    if plugin_for(config) != DEFAULT_PLUGIN:
        return _check('joints', True, '非 DM 硬件，关节反馈由 LeRobot 自行校验')
    try:
        missing = check_joint_feedback(config)
    except Exception as exc:
        return _check('joints', False, f'关节反馈检查失败：{exc}')
    if missing:
        return _check('joints', False, '无反馈关节：' + ', '.join(missing) + '。' + FEEDBACK_HINT, missing)
    return _check('joints', True, 'DM 从臂电机均有反馈')


def preflight(overrides: dict | None = None) -> dict:
    config = _merge(plain(load([])), _expand(overrides or {}))
    validate(config)
    resolved = wrap(config)
    checks = [_serial(resolved), _cameras(resolved), _joints(resolved)]
    return {'ok': all(item['ok'] for item in checks), 'checks': checks}
