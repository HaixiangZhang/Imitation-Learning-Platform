"""相机扫描、单帧测试和绑定保存。

扫描/测试只打开一次设备并立即释放；绑定时把结果写回 ``configs/camera/<group>.yaml``，
保存后重新校验，需要重启采集任务才能生效。
"""

from __future__ import annotations

from ...config import camera_binding, load
from ...hardware import cameras as camera_hardware
from ...hardware.dm_arm.params import camera_devices
from ...paths import CONFIG_DIR

BACKUP_DIR = camera_binding.BACKUP_DIR


def _join(*parts: str) -> str:
    return '；'.join(part for part in parts if part)


def scan() -> dict:
    """枚举可用相机，并标记哪些已在 camera.devices 中绑定。"""
    configured: dict = {}
    warning = ''
    try:
        configured = camera_devices(load([], config_dir=CONFIG_DIR))
    except Exception as exc:
        warning = f'读取 camera.devices 失败：{exc}'
    try:
        found = camera_hardware.scan_cameras(configured)
    except RuntimeError as exc:
        return {'cameras': [], 'configured': sorted(configured), 'warning': _join(warning, str(exc))}
    if not found:
        warning = _join(warning, '未检测到可用相机：/dev/video* 与 0..9 索引均无法打开')
    return {'cameras': found, 'configured': sorted(configured), 'warning': warning}


def test(device: str, width: int | None = None, height: int | None = None, fps: float | None = None) -> dict:
    """抓取一帧用于确认设备可用；失败返回 ok=false 和可读原因。"""
    try:
        return camera_hardware.test_camera(device, width, height, fps)
    except RuntimeError as exc:
        return {'ok': False, 'image': None, 'width': 0, 'height': 0, 'fps': 0.0, 'message': str(exc)}


def bind(
    name: str,
    device: str,
    width: int,
    height: int,
    fps: float,
    group: str | None = None,
    backend: int | None = None,
) -> dict:
    result = camera_binding.bind(
        CONFIG_DIR,
        group or camera_binding.default_group(CONFIG_DIR),
        name,
        device,
        width,
        height,
        fps,
        camera_binding.DEFAULT_BACKEND if backend is None else backend,
        backup_dir=BACKUP_DIR,
    )
    return {
        'ok': True,
        'file': result['file'],
        'name': result['name'],
        'keys': result['keys'],
        'restart_required': True,
    }


def unbind(name: str, group: str | None = None) -> dict:
    result = camera_binding.unbind(
        CONFIG_DIR,
        group or camera_binding.default_group(CONFIG_DIR),
        name,
        backup_dir=BACKUP_DIR,
    )
    return {
        'ok': True,
        'file': result['file'],
        'name': result['name'],
        'keys': result['keys'],
        'restart_required': True,
    }
