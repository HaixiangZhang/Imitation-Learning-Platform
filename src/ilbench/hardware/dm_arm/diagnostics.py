"""独立检查主从臂通信及启动姿态，不进入电机使能流程。"""


def diagnose(config, mode: str) -> dict:
    from . import teleop
    from .params import preflight_ports, safety_limits

    checks = []
    for side, label in [('robot', '从臂'), ('teleoperator', '主臂')]:
        if side == 'teleoperator' and mode == 'keyboard':
            continue
        args = config[side]['args']
        prefix = f"{label} {args.get('port')} @ {args.get('baudrate')}"
        try:
            preflight_ports(config, sides=(side,))
            if side == 'robot':
                from .feedback import check_joint_feedback

                missing = check_joint_feedback(config)
                if missing:
                    raise RuntimeError('无反馈：' + ', '.join(missing))
                if mode != 'keyboard':
                    actual = teleop.read_follower_angles(config)
            else:
                mapped = teleop.read_mapped_angles(config)
        except Exception as exc:
            checks.append({'ok': False, 'message': f'{prefix} 检查失败，请核对接线、供电和串口：{exc}'})
        else:
            checks.append({'ok': True, 'message': f'{prefix} 全部关节有反馈'})
    if mode != 'keyboard' and all(item['ok'] for item in checks):
        try:
            message = teleop.check_alignment(mapped, actual, safety_limits(config), teleop.startup_limit(config))
        except ValueError as exc:
            checks.append({'ok': False, 'message': str(exc)})
        else:
            checks.append({'ok': True, 'message': message})
    return {'ok': all(item['ok'] for item in checks), 'checks': checks}
