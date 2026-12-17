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
            else:
                from ...hardware.dm_arm.check import read_leader_positions

                read_leader_positions(config)
        except Exception as exc:
            checks.append({'ok': False, 'message': f'{prefix} 检查失败，请核对接线、供电和串口：{exc}'})
        else:
            checks.append({'ok': True, 'message': f'{prefix} 全部关节有反馈'})
    return {'ok': all(item['ok'] for item in checks), 'checks': checks}
