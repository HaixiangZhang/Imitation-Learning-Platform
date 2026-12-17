"""测试公共夹具与辅助：相机名/设备从当前相机配置推导，避免测试写死某一台机器的命名。

`configs/camera/dm_arm.yaml` 在不同机器上绑定的是不同摄像头（video6 / video8 / USB Camera），
测试断言必须跟着配置走；确需固定名称的用例自行用 monkeypatch 构造临时配置。
"""

import yaml

from ilbench.paths import CONFIG_DIR

IMAGE_PREFIX = 'observation.images.'
CAMERA_GROUP = CONFIG_DIR / 'camera' / 'dm_arm.yaml'


def _camera_data() -> dict:
    data = yaml.safe_load(CAMERA_GROUP.read_text('utf-8'))
    if not isinstance(data, dict):
        raise RuntimeError(f'{CAMERA_GROUP} 根节点必须是映射')
    return data


def camera_name() -> str:
    """camera.devices 的第一个相机名；没有设备时退回 camera.keys 的第一项。"""
    data = _camera_data()
    devices = data.get('devices') or {}
    if devices:
        return str(next(iter(devices)))
    for key in data.get('keys') or []:
        if str(key).startswith(IMAGE_PREFIX):
            return str(key)[len(IMAGE_PREFIX):]
    raise RuntimeError(f'{CAMERA_GROUP} 没有配置任何相机，测试无法推导相机名')


def camera_key() -> str:
    """相机名对应的 observation.images.* feature 名。"""
    return IMAGE_PREFIX + camera_name()


def camera_device() -> str:
    """第一个相机配置的设备路径或索引。"""
    device = (_camera_data().get('devices') or {}).get(camera_name()) or {}
    path = device.get('index_or_path') if isinstance(device, dict) else None
    if path is None:
        raise RuntimeError(f'{CAMERA_GROUP} 的相机 {camera_name()!r} 没有 index_or_path')
    return str(path)
