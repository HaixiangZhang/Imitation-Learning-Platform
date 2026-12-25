"""真机闭环：读从臂位置与相机帧 -> 策略函数 -> 安全裁剪 -> 可选下发。

``execute=False`` 只记录动作（dry-run），``True`` 时才真正下发；两者都写
``predictions.json`` 到 ``logging.output``。lerobot 与相机依赖全部延迟导入。
"""

from __future__ import annotations

import base64
import json
import time
import signal
import threading
from contextlib import contextmanager

import numpy as np

from .. import result
from ..config import snapshot
from ..hardware.dm_arm.params import preflight_ports
from ..policies.observations import camera_aliases, policy_inputs
from .safety import Safety

EXECUTE_HINT = (
    '真机执行必须显式确认：execute=True 时还需 confirm=True'
    '（CLI 用 inference.confirm_execute=true）'
)


@contextmanager
def _stop_on_termination():
    """让作业停止信号经过 finally，断开从臂和相机。"""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_live(policy_fn, config, *, local: bool):
    with _stop_on_termination():
        report = rollout(policy_fn, config, steps=config.inference.max_steps,
                         execute=config.inference.execute, confirm=config.inference.confirm_execute,
                         local=local)
    latency = sum(report['latencies']) / len(report['latencies'])
    summary = {'steps': report['steps'], 'latency_ms': round(latency, 3), 'executed': report['executed']}
    mode = '本地' if local else '远程'
    if report.get('async_enabled'):
        mode = '远程异步'
        summary.update(chunks=len(report['latencies']), stale_chunks=report['stale_chunks'])
        if report['stale_chunks']:
            mode += '（含超时序列，仅供只读分析）'
    result.write(config, result.payload(
        'inference', 'success', f"{mode}推理 {report['steps']} 步，latency={latency:.3f}ms，执行={report['executed']}",
        metrics=summary, artifacts=[result.artifact('predictions', snapshot(config) / 'predictions.json')],
    ))
    print(json.dumps(summary, ensure_ascii=False))
    return summary


def rollout(policy_fn, config, steps: int = 300, execute: bool = False, confirm: bool = False, *, local=False):
    if type(execute) is not bool or type(confirm) is not bool or (execute and not confirm):
        raise ValueError(EXECUTE_HINT)
    if type(steps) is not int or steps < 1:
        raise ValueError('rollout steps 必须 >= 1')

    max_age = config.safety.max_action_age_s
    if type(max_age) not in (int, float) or not np.isfinite(max_age) or max_age <= 0:
        raise ValueError('safety.max_action_age_s 必须为有限正数')
    if not local and execute and config.remote.get('preview_low_bandwidth'):
        raise ValueError('低带宽预览仅限只读，无法用于真机执行')
    safety = Safety(config.safety)
    names = _joint_names()
    if not local and config.remote.get('async_enabled'):
        from .async_rollout import run_sequence

        report = run_sequence(policy_fn, config, steps, execute, names, safety)
        return _save_report(config, report)
    aliases = camera_aliases(config.camera['keys'], policy_fn) if local else {}

    def predict(arm):
        sampled = time.monotonic()
        observations = _observations(arm, config, names, local=local)
        current = np.asarray(observations['state'], dtype=float)
        started = time.perf_counter()
        inputs = policy_inputs(observations, config, aliases) if local else observations
        action = np.asarray(policy_fn(inputs), dtype=float)
        latency = round((time.perf_counter() - started) * 1000, 3)
        if action.shape != current.shape or not np.isfinite(action).all():
            raise ValueError(f'策略输出应为 {current.size} 维有限数值，实际 shape={action.shape}')
        target = _clip(action, current, safety)
        safety.check(target, current)
        return sampled, target.tolist(), latency

    # 连接可写从臂本身会使能和回零。先用真实只读观测试算，不复用动作或策略队列。
    probe_cpu = False
    if local and execute:
        import torch  # 在连接前加载推理依赖，导入时间不计入控制时限。
        probe_cpu = torch.device(config.inference.device).type == 'cpu'

    if probe_cpu:
        probe = _open_arm(config, read_only=True)
        try:
            sampled, _, _ = predict(probe)
            elapsed = time.monotonic() - sampled
            if elapsed > max_age:
                raise TimeoutError(
                    f'CPU 只读预检观测已过期（{elapsed:.3f}s > {max_age}s），拒绝使能。'
                    '请检查相机延迟，改用轻量策略或显式配置可用的推理加速设备'
                )
        finally:
            probe.disconnect()
            if hasattr(policy_fn, 'reset'):
                policy_fn.reset()

    actions, latencies, executed = [], [], False
    arm = _open_arm(config, read_only=not execute)
    try:
        for _ in range(steps):
            sampled, target, latency = predict(arm)
            latencies.append(latency)
            actions.append(target)
            if execute:
                if time.monotonic() - sampled > max_age:
                    raise TimeoutError('观测已过期，丢弃动作并停止推理，请检查模型延迟与网络')
                arm.send_action({f'{name}.pos': value for name, value in zip(names, target)})
                executed = True
    finally:
        arm.disconnect()

    if getattr(arm, 'disable_failed', False):
        raise RuntimeError('从臂失能失败，请立即检查设备状态')
    report = {'camera_aliases': aliases, 'mode': 'local' if local else 'remote', 'steps': len(actions), 'actions': actions, 'latencies': latencies,
              'executed': executed}
    return _save_report(config, report)


def _save_report(config, report):
    output = snapshot(config)
    (output / 'predictions.json').write_text(json.dumps(report, indent=2))
    return report


def _clip(action, current, safety):
    """先按 safety.lower/upper 限位裁剪，再按 max_delta 限制单步变化量（速度）。"""
    limited = np.clip(action, safety.lo, safety.hi)
    stepped = np.clip(limited, current - safety.delta, current + safety.delta)
    return np.clip(stepped, safety.lo, safety.hi)


def _observations(arm, config, names, *, local=False) -> dict:
    """只在远程传输时压缩画面，本地保留原始 RGB。"""
    raw = arm.get_observation()
    return _from_raw(raw, config, names, local=local)


def _from_raw(raw, config, names, *, local=False):
    images = {}
    state = [float(raw[f'{name}.pos']) for name in names]
    if not np.isfinite(state).all():
        raise ValueError('关节反馈包含非有限值，停止推理')
    keys = config.camera['keys'] if local else _image_keys(config)
    for key in keys:
        name = key.removeprefix('observation.images.')
        if name not in raw:
            raise ValueError(f'相机 {name} 没有画面，请检查 configs/camera 绑定是否可用')
        images[key] = raw[name] if local else _encode(
            raw[name], low_bandwidth=config.remote.get('preview_low_bandwidth') is True
        )
    return {'state': state, 'images': images}


def _image_keys(config) -> list[str]:
    return list(config.remote.get('image_keys') or []) or list(config.camera.get('keys') or [])


def _encode(frame, *, low_bandwidth=False) -> str:
    if isinstance(frame, (bytes, bytearray)):
        return base64.b64encode(frame).decode('ascii')
    import cv2

    # 默认只优化熵编码，显式开启低带宽预览时才降低量化质量。
    params = [cv2.IMWRITE_JPEG_OPTIMIZE, 1]
    if low_bandwidth:
        params.extend([cv2.IMWRITE_JPEG_QUALITY, 75])
    ok, buffer = cv2.imencode('.jpg', cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), params)
    if not ok:
        raise RuntimeError('相机帧 JPEG 编码失败')
    return base64.b64encode(buffer).decode('ascii')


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

    if config.robot.type != 'ilbench_dm_follower':
        raise ValueError('实时推理目前只支持 DM 单从臂')
    preflight_ports(config, sides=("robot",))
    arm = DMFollower(follower_config(config, with_cameras=True))
    arm.connect(read_only=read_only)
    return arm
