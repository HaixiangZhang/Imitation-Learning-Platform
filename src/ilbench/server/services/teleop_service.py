"""遥操作会话注册表：整个服务进程共用一个会话。

路由只通过 ``get_session()`` 取会话，测试可以直接 monkeypatch 它换成 fake 会话。
"""

from __future__ import annotations

from ...runtime.teleop_session import TeleopSession

_session: TeleopSession | None = None


def get_session() -> TeleopSession:
    global _session
    if _session is None:
        _session = TeleopSession()
    return _session
