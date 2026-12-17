"""相机绑定写入：用 ruamel 保留注释和缩进，备份后原子替换，失败回滚。

只允许修改 ``configs/camera/<group>.yaml``；组名和相机名做基本合法性校验，
拒绝路径分隔符、``..``、绝对路径和符号链接，避免写到 configs 之外。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from ruamel.yaml.comments import CommentedMap, CommentedSeq

from ..paths import VAR_DIR
from . import source

BACKUP_DIR = VAR_DIR / 'config-backups'
GROUP_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-')
IMAGE_PREFIX = 'observation.images.'
DEVICE_TYPE = 'opencv'
DEFAULT_BACKEND = 200
MAX_NAME = 64


def default_group(config_dir) -> str:
    """读取 configs/config.yaml 的 defaults 中 camera 组名。"""
    path = Path(config_dir) / 'config.yaml'
    if not path.is_file():
        raise ValueError(f'缺少配置文件：{path}')
    data = source.parse(path.read_text('utf-8'))
    for entry in (data or {}).get('defaults') or []:
        if isinstance(entry, dict) and entry.get('camera'):
            return str(entry['camera'])
    raise ValueError('configs/config.yaml 的 defaults 中没有 camera 组')


def _check_group(group) -> str:
    text = str(group or '').strip()
    if not text or not set(text) <= GROUP_CHARS:
        raise ValueError(f'非法的 camera 组名：{group!r}；只允许字母、数字、下划线和短横线')
    return text


def _check_name(name) -> str:
    text = str(name or '').strip()
    if not text:
        raise ValueError('相机名不能为空')
    if len(text) > MAX_NAME:
        raise ValueError(f'相机名过长（最多 {MAX_NAME} 个字符）：{text}')
    if any(char in text for char in ('/', '\\', '\x00')) or text in {'.', '..'}:
        raise ValueError(f'非法的相机名：{text!r}')
    return text


def _check_device(device) -> str:
    text = str(device or '').strip()
    if not text:
        raise ValueError('相机设备不能为空；请填写 /dev/video* 或相机索引')
    if '\x00' in text:
        raise ValueError(f'非法的相机设备：{device!r}')
    return text


def _target(config_dir, group: str) -> Path:
    root = (Path(config_dir) / 'camera').resolve()
    target = root / f'{group}.yaml'
    if target.is_symlink():
        raise ValueError(f'不允许写入符号链接：camera/{group}.yaml')
    resolved = target.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f'camera 配置文件越界：camera/{group}.yaml')
    if not target.is_file():
        raise ValueError(f'camera 组不存在：configs/camera/{group}.yaml')
    return target


def _display(config_dir, group: str) -> str:
    return f'{Path(config_dir).name}/camera/{group}.yaml'


def _number(value, label: str, minimum: float) -> int | float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{label} 必须是数字：{value!r}') from exc
    if number <= minimum:
        raise ValueError(f'{label} 必须大于 {minimum:g}：{number:g}')
    return int(number) if number.is_integer() else number


def _backup(target: Path, backup_dir) -> Path:
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    folder = Path(backup_dir) / stamp
    suffix = 1
    while folder.exists():
        folder = Path(backup_dir) / f'{stamp}-{suffix}'
        suffix += 1
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / target.name
    shutil.copy2(target, dest)
    return dest


def _write(target: Path, content: str) -> None:
    handle, temp = tempfile.mkstemp(dir=target.parent, prefix='.camera-', suffix='.yaml')
    path = Path(temp)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.chmod(path, target.stat().st_mode & 0o777)
        os.replace(path, target)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _record_fps(config) -> float | None:
    record = (config or {}).get('record') or {}
    value = record.get('fps')
    return float(value) if value is not None else None


def _validate(config_dir, group: str, target: Path) -> None:
    """写入后校验：整体配置能通过 loader，且该 camera 文件满足 keys/devices/fps 约束。"""
    from .loader import load, plain, wrap

    configured = load([], config_dir=config_dir)
    camera = plain(source.parse(target.read_text('utf-8')))
    if not isinstance(camera, dict):
        raise ValueError(f'{_display(config_dir, group)}: 根节点必须是映射')
    if camera.get('devices'):
        from ..hardware.dm_arm.params import camera_devices

        fps = _record_fps(configured)
        # record.fps 缺失时按 0 比较，让 camera_devices 给出明确的 fps 不一致错误。
        camera_devices(wrap({'camera': camera, 'record': {'fps': 0 if fps is None else fps}}))


def _apply(data, name: str, device: str, width, height, fps, backend: int) -> list[str]:
    devices = data.get('devices')
    if devices is None:
        devices = CommentedMap()
        data['devices'] = devices
    elif not isinstance(devices, dict):
        raise ValueError('camera.devices 必须是映射')

    entry = devices.get(name)
    if not isinstance(entry, dict):
        entry = CommentedMap()
        devices[name] = entry
    entry['type'] = DEVICE_TYPE
    entry['index_or_path'] = device
    entry['width'] = width
    entry['height'] = height
    entry['fps'] = fps
    entry['backend'] = backend

    keys = data.get('keys')
    if keys is None:
        keys = CommentedSeq()
        data['keys'] = keys
    elif not isinstance(keys, list):
        raise ValueError('camera.keys 必须是列表')
    images = list(keys)
    key = IMAGE_PREFIX + name
    if key not in images:
        keys.append(key)
        images.append(key)
    return [str(item) for item in images]


def _remove(data, name: str) -> list[str]:
    devices = data.get('devices')
    if not isinstance(devices, dict) or name not in devices:
        raise ValueError(f'camera 配置里没有该相机：{name}；请先在相机测试弹窗里绑定，或检查相机名是否一致')
    del devices[name]

    keys = data.get('keys')
    if keys is None:
        return []
    if not isinstance(keys, list):
        raise ValueError('camera.keys 必须是列表')
    key = IMAGE_PREFIX + name
    if key in keys:
        keys.remove(key)
    return [str(item) for item in keys]


def unbind(config_dir, group, name, backup_dir=None) -> dict:
    """把相机从 camera 组删除，返回 ``{file, name, keys, backup}``。"""
    group = _check_group(group)
    name = _check_name(name)

    target = _target(config_dir, group)
    text = target.read_text('utf-8')
    try:
        data = source.parse(text)
    except Exception as exc:
        raise ValueError(f'{_display(config_dir, group)}: YAML 解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise ValueError(f'{_display(config_dir, group)}: 根节点必须是映射')

    keys = _remove(data, name)
    updated = source.dump(data)
    try:
        source.parse(updated)
    except Exception as exc:
        raise ValueError(f'{_display(config_dir, group)}: 生成内容无法解析：{exc}') from exc

    backup = _backup(target, backup_dir or BACKUP_DIR)
    original = text
    _write(target, updated)
    try:
        _validate(config_dir, group, target)
    except Exception:
        _write(target, original)
        raise
    return {
        'file': _display(config_dir, group),
        'name': name,
        'keys': keys,
        'backup': str(backup),
    }


def bind(
    config_dir,
    group,
    name,
    device,
    width,
    height,
    fps,
    backend=DEFAULT_BACKEND,
    backup_dir=None,
) -> dict:
    """把相机写入 camera 组，返回 ``{file, name, keys, backup}``。"""
    from .loader import load

    group = _check_group(group)
    name = _check_name(name)
    device = _check_device(device)
    width = _number(width, '相机宽度', 0)
    height = _number(height, '相机高度', 0)
    fps = _number(fps, '相机帧率', 0)
    backend = int(_number(backend, '相机 backend', 0))

    target = _target(config_dir, group)
    baseline = load([], config_dir=config_dir)
    record_fps = _record_fps(baseline)
    if record_fps is not None and float(fps) != record_fps:
        raise ValueError(f'相机帧率 {fps:g} 必须等于 record.fps={record_fps:g}；请先修改 record 组')

    text = target.read_text('utf-8')
    try:
        data = source.parse(text)
    except Exception as exc:
        raise ValueError(f'{_display(config_dir, group)}: YAML 解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise ValueError(f'{_display(config_dir, group)}: 根节点必须是映射')

    keys = _apply(data, name, device, width, height, fps, backend)
    updated = source.dump(data)
    try:
        source.parse(updated)
    except Exception as exc:
        raise ValueError(f'{_display(config_dir, group)}: 生成内容无法解析：{exc}') from exc

    backup = _backup(target, backup_dir or BACKUP_DIR)
    original = text
    _write(target, updated)
    try:
        _validate(config_dir, group, target)
    except Exception:
        _write(target, original)
        raise
    return {
        'file': _display(config_dir, group),
        'name': name,
        'keys': keys,
        'backup': str(backup),
    }
