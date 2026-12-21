"""服务端运行时诊断：只读探测解释器、依赖、GPU、串口和相机，不打开任何设备。"""

from __future__ import annotations

import functools
import importlib.metadata
import logging
import platform
import sys
from pathlib import Path

from ..paths import PROJECT_ROOT
from .accelerator import cuda_possible

logger = logging.getLogger('ilbench.server.runtime')

PACKAGES = ('fastapi', 'torch', 'lerobot')
SERIAL_DIR = Path('/dev')
SERIAL_GLOBS = ('com-*', 'ttyUSB*', 'ttyACM*')


def _version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return None


@functools.lru_cache(maxsize=1)
def _cuda_info() -> dict:
    """延迟导入 torch；结果缓存，避免每次请求都加载重型依赖。"""
    try:
        import torch
    except Exception as exc:  # ImportError 或环境缺库
        return {'available': False, 'devices': [], 'cuda': None, 'error': f'torch unavailable: {exc}'}
    try:
        available = bool(torch.cuda.is_available())
        devices = [torch.cuda.get_device_name(index) for index in range(torch.cuda.device_count())] if available else []
        return {'available': available, 'devices': devices, 'cuda': getattr(torch.version, 'cuda', None), 'error': ''}
    except Exception as exc:
        return {'available': False, 'devices': [], 'cuda': None, 'error': str(exc)}


def _port_entry(path: Path) -> dict:
    stat = None
    try:
        stat = path.stat()
    except OSError:
        pass
    return {
        'path': str(path),
        'name': path.name,
        'exists': stat is not None,
        'symlink': path.is_symlink(),
        'target': str(path.resolve()) if stat is not None and path.is_symlink() else None,
        'mtime': int(stat.st_mtime) if stat is not None else None,
        'configured': False,
    }


def _configured_ports(config) -> list[str]:
    ports = []
    for label in ('robot', 'teleoperator'):
        group = config.get(label) or {}
        port = (group.get('args') or {}).get('port')
        if port:
            ports.append(str(port))
    return ports


def _serial_ports(config=None) -> list[dict]:
    entries: dict[str, dict] = {}
    for pattern in SERIAL_GLOBS:
        for path in sorted(SERIAL_DIR.glob(pattern)):
            entries.setdefault(str(path), _port_entry(path))
    if config is not None:
        for value in _configured_ports(config):
            entry = entries.get(value)
            if entry is None:
                entry = entries[value] = _port_entry(Path(value))
            entry['configured'] = True
    return list(entries.values())


def _camera_entries(config) -> list[dict]:
    devices = (config.camera.get('devices') if config is not None else None) or {}
    entries = []
    for name, device in devices.items():
        raw = device.get('index_or_path')
        # 只判断节点是否存在，不打开相机。
        exists = Path(str(raw)).expanduser().exists() if raw is not None and str(raw).startswith('/') else None
        entries.append(
            {
                'name': name,
                'type': device.get('type', 'opencv'),
                'device': None if raw is None else str(raw),
                'exists': exists,
                'width': int(device.get('width') or 0),
                'height': int(device.get('height') or 0),
                'fps': float(device.get('fps') or 0),
            }
        )
    return entries


def runtime_info(config=None) -> dict:
    config_error = ''
    if config is None:
        try:
            from ..config import load

            config = load([])
        except Exception as exc:
            config_error = f'{type(exc).__name__}: {exc}'
            logger.warning('runtime info cannot load config: %s', exc)
    offline = True
    if config is not None:
        offline = bool((config.get('hub') or {}).get('offline', True))
    return {
        'python': {
            'executable': sys.executable,
            'version': platform.python_version(),
            'implementation': platform.python_implementation(),
        },
        'project_root': str(PROJECT_ROOT),
        'offline': offline,
        'packages': {name: _version(name) for name in PACKAGES},
        'gpu': _cuda_info() if cuda_possible() else {
            'available': False, 'devices': [], 'cuda': None, 'error': '',
        },
        'serial_ports': _serial_ports(config),
        'cameras': _camera_entries(config),
        'config_error': config_error,
    }
