"""遥操作会话注册表：整个服务进程共用一个会话。

路由只通过 ``get_session()`` 取会话，测试可以直接 monkeypatch 它换成 fake 会话。
"""

from __future__ import annotations

from .arm_settings import settings
from ...runtime.teleop_session import TeleopSession, without_leader_gripper

_session = TeleopSession()


def get_session() -> TeleopSession:
    return _session


def diagnose(mode: str) -> dict:
    """Independently report both buses without entering motor configuration."""
    from ...config import load
    from ...hardware.dm_arm import diagnostics

    config = load([])
    if mode == 'hybrid':
        config = without_leader_gripper(config)
    return diagnostics.diagnose(config, mode)
