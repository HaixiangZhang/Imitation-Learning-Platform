"""真机闭环：读从臂位置与相机帧 -> 策略函数 -> 安全裁剪 -> 可选下发。

``execute=False`` 只记录动作（dry-run），``True`` 时才真正下发；两者都写
``predictions.json`` 到 ``logging.output``。lerobot 与相机依赖全部延迟导入。
"""

from __future__ import annotations

import base64
import json
import time

import numpy as np

from ..config import snapshot
from ..hardware.dm_arm.params import preflight_ports
from .safety import Safety

EXECUTE_HINT = (
    '真机执行必须显式确认：execute=True 时还需 confirm=True'
    '（远程推理 CLI 用 inference.confirm_execute=true）'
)


def rollout(policy_fn, config, steps: int = 300, execute: bool = False, confirm: bool = False):
    if execute and confirm is not True:
        raise ValueError(EXECUTE_HINT)
    if int(steps) < 1:
        raise ValueError('rollout steps 必须 >= 1')

    safety = Safety(config.safety)
    names = _joint_names()
    arm = _open_arm(config, read_only=not execute)
    actions, latencies, executed = [], [], False
    try:
        for _ in range(int(steps)):
            observations = _observations(arm, config, names)
            current = np.asarray(observations['state'], dtype=float)
            started = time.perf_counter()
            action = np.asarray(policy_fn(observations), dtype=float)
            latencies.append(round((time.perf_counter() - started) * 1000, 3))
            if action.shape != current.shape or not np.isfinite(action).all():
                raise ValueError(
                    f'策略输出应为 {current.size} 维有限数值，实际 shape={action.shape}'
                )
            target = _clip(action, current, safety)
            actions.append(target.tolist())
            if execute:
                arm.send_action({f'{name}.pos': value for name, value in zip(names, target.tolist())})
                executed = True
    finally:
        arm.disconnect()

    report = {'steps': len(actions), 'actions': actions, 'latencies': latencies,
              'executed': executed}
    output = snapshot(config)
    (output / 'predictions.json').write_text(json.dumps(report, indent=2))
    return report


def _clip(action, current, safety):
    """先按 safety.lower/upper 限位裁剪，再按 max_delta 限制单步变化量（速度）。"""
    limited = np.clip(action, safety.lo, safety.hi)
    stepped = np.clip(limited, current - safety.delta, current + safety.delta)
    return np.clip(stepped, safety.lo, safety.hi)


def _observations(arm, config, names) -> dict:
    """把从臂观测整理成远端策略的输入：关节状态 + 选定相机的 JPEG（base64）。"""
    raw = arm.get_observation()
    images = {}
    for key in _image_keys(config):
        name = key.removeprefix('observation.images.')
        if name not in raw:
            raise ValueError(f'相机 {name} 没有画面，请检查 configs/camera 绑定是否可用')
        images[key] = _encode(raw[name])
    return {'state': [float(raw[f'{name}.pos']) for name in names], 'images': images}


def _image_keys(config) -> list[str]:
    return list(config.remote.get('image_keys') or []) or list(config.camera.get('keys') or [])


def _encode(frame) -> str:
    if isinstance(frame, (bytes, bytearray)):
        return base64.b64encode(bytes(frame)).decode('ascii')
    import cv2

    ok, buffer = cv2.imencode('.jpg', frame)
    if not ok:
        raise RuntimeError('相机帧 JPEG 编码失败')
    return base64.b64encode(buffer.tobytes()).decode('ascii')


def _joint_names() -> tuple[str, ...]:
    from ..hardware.dm_arm.robot import JOINT_NAMES

    return tuple(JOINT_NAMES)


def read_observation(config) -> dict:
    """只读取一帧关节与相机观测，不使能、不回零、不写电机参数。"""
    names = _joint_names()
    arm = _open_arm(config, read_only=True)
    try:
        return _observations(arm, config, names)
    finally:
        arm.disconnect()


def _open_arm(config, *, read_only: bool):
    """按配置连接从臂（含相机）；lerobot 依赖在这里延迟导入。"""
    from ..hardware.dm_arm.robot import DMFollower
    from ..hardware.dm_arm.runtime import follower_config

    preflight_ports(config, sides=("robot",))
    arm = DMFollower(follower_config(config, with_cameras=True))
    arm.connect(read_only=read_only)
    return arm
