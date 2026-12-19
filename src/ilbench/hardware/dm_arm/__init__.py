"""DM 机械臂驱动包。

LeRobot 通过 ``--robot.discover_packages_path=ilbench.hardware.dm_arm`` 加载本包，
再按 ``DMFollowerConfig`` -> ``DMFollower`` 的命名约定实例化设备。
"""

from __future__ import annotations

import importlib

_EXPORTS = {
    "DMFollowerConfig": ("config", "DMFollowerConfig"),
    "DMLeaderConfig": ("config", "DMLeaderConfig"),
    "DMKeyboardConfig": ("config", "DMKeyboardConfig"),
    "DMKeyboard": ("record_keyboard", "DMKeyboard"),
    "DMFollower": ("robot", "DMFollower"),
    "DMLeader": ("teleoperator", "DMLeader"),
}


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module_name, attribute = _EXPORTS[name]
    value = getattr(importlib.import_module(f"{__name__}.{module_name}"), attribute)
    globals()[name] = value
    return value
