"""DM 从臂关节反馈检查：只读，不使能、不切模式、不下发运动。

用于采集启动前和 ``POST /api/hardware/preflight`` 提前发现掉线的电机，
运行期仍由 LeRobot 自身的报错负责；非 DM 硬件直接返回空列表。
"""

from __future__ import annotations

REFRESH_ATTEMPTS = 3


def check_joint_feedback(config) -> list[str]:
    """返回无反馈的关节名列表；全部在线时返回空列表。"""
    from .params import DEFAULT_PLUGIN, plugin_for

    if plugin_for(config) != DEFAULT_PLUGIN:
        return []

    from .can import MotorBus, MotorParam

    try:
        from .robot import follower_motors
    except ImportError as exc:
        raise RuntimeError(f'关节反馈检查需要 lerobot：{exc}') from exc

    port = config.robot.args.port
    baudrate = int(config.robot.args.baudrate)
    missing: list[str] = []
    bus = MotorBus(port, baudrate)
    try:
        bus.connect()
        for name, motor in follower_motors().items():
            bus.add_motor(motor)
            for _ in range(REFRESH_ATTEMPTS):
                bus.refresh_motor_status(motor)
            if bus.read_motor_param(motor, MotorParam.CTRL_MODE) is None:
                missing.append(name)
    finally:
        bus.close()
    return missing
