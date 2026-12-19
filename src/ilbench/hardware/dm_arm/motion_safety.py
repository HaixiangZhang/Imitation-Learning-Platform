"""DM 关节读数、主从姿态对齐和运动安全校验，不访问设备。"""

import math

JOINT_NAMES = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')


def positions(observation: dict) -> list[float]:
    values = [float(observation[f'{name}.pos']) for name in JOINT_NAMES]
    for name, value in zip(JOINT_NAMES, values):
        if not math.isfinite(value):
            raise ValueError(f'{name} 当前={value}，遥操作关节读数非有限数值，请检查主从臂反馈')
    return values


def follow_rate(config: dict, override: float | None = None) -> float:
    rate = float(config['teleoperator'].get('freq', 0) if override is None else override)
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError('teleoperator.freq 必须为有限正数')
    return rate


def startup_limit(config: dict) -> tuple[float, float]:
    value = config['teleop'].get('startup_max_error_rad')
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < math.pi:
        raise ValueError('teleop.startup_max_error_rad 必须是大于 0 且小于 π 的有限弧度值')
    tolerance = config['teleop'].get('startup_tolerance_rad')
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('teleop.startup_tolerance_rad 必须是非负有限弧度值')
    return float(value), float(tolerance)


def check_alignment(leader: list[float], follower: list[float], limits: dict, threshold: tuple[float, float]) -> str:
    """核对绝对跟随启动前的映射角差和从臂实测位置。"""
    if not limits or len(leader) < 6 or len(follower) < 6:
        raise ValueError('缺少六轴反馈或安全限位，无法检查主从映射')
    max_error, tolerance = threshold
    errors, gaps, warnings = [], [], []
    for i, name in enumerate(JOINT_NAMES[:6]):
        q, actual = leader[i], follower[i]
        if not math.isfinite(q) or not math.isfinite(actual):
            raise ValueError(f'{name} 当前={actual} rad，目标={q} rad，主从反馈非有限值，无法检查映射')
        low, high = limits['lower'][i], limits['upper'][i]
        gap = abs(q - actual)
        gaps.append(gap)
        excess = max(low - actual, actual - high, 0.0)
        allowed = min(tolerance, limits['max_delta'][i])
        if actual < low - allowed or actual > high + allowed:
            errors.append(f'{name} 当前={actual:.6g} rad，目标={q:.6g} rad，从臂 {math.degrees(actual):.3f}° 超出安全范围 '
                          f'[{math.degrees(low):.2f}°, {math.degrees(high):.2f}°]，启动容差 {math.degrees(allowed):.3f}°，请核对从臂零位和姿态')
        elif excess > 0:
            warnings.append(f'{name} 从臂偏出边界 {math.degrees(excess):.3f}°（启动容差 {math.degrees(allowed):.3f}°），目标将限制在行程内')
        if gap > max_error:
            errors.append(f'{name} 当前={actual:.6g} rad，目标={q:.6g} rad，主臂映射 {math.degrees(q):.2f}°，从臂 {math.degrees(actual):.2f}°，'
                          f'角差 {math.degrees(gap):.2f}° 超过 {math.degrees(max_error):.2f}°，请先对齐姿态')
    summary = f'六轴最大角差 {math.degrees(max(gaps)):.2f}°（{JOINT_NAMES[gaps.index(max(gaps))]}）'
    if errors:
        raise ValueError('；'.join([summary, *errors]))
    return '；'.join([summary, *warnings])


def leader_change(leader: list[float], previous: list[float]) -> list[float]:
    """编码器跨圈或异常跳变不能当作反方向的大幅运动。"""
    delta = [q - prev for q, prev in zip(leader[:6], previous[:6])]
    for i, change in enumerate(delta):
        if abs(change) > math.pi:
            raise ValueError(
                f'{JOINT_NAMES[i]} 主臂角度跳变超过半圈，当前主臂基准={previous[i]:.8g} rad，'
                f'目标={leader[i]:.8g} rad，请核对主臂零位和编码器范围'
            )
    return delta
