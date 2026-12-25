"""远端单请求预取。相机、关节反馈和下发始终由主线程独占。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from . import rollout


@dataclass
class Plan:
    sampled: float
    received: float
    actions: np.ndarray

    def deadline(self, period, max_age):
        return self.sampled + min(len(self.actions) * period, max_age)


def run_sequence(predict, config, steps, execute, names, safety):
    period = 1 / config.remote.control_hz
    size = config.remote.chunk_size
    max_age = config.safety.max_action_age_s
    actions, latencies, ages = [], [], []
    stale = 0

    def request(sampled, obs):
        response = predict(obs, size)
        if not response['ok']:
            raise RuntimeError('远端序列预测失败：' + response['message'])
        values = np.asarray(response['actions'], dtype=float)
        if (values.ndim != 2 or values.shape[1] != len(names) or not 2 <= len(values) <= size
                or not np.isfinite(values).all()):
            raise ValueError('预测序列的长度、关节数或数值异常')
        return Plan(sampled, time.monotonic(), values)

    if execute:
        # 含采样、图像上传、模型和回程的预检。正式连接后重新采样，绝不沿用试算动作。
        probe = rollout._open_arm(config, read_only=True)
        try:
            start = time.monotonic()
            plan = request(start, rollout._observations(probe, config, names))
            elapsed = plan.received - start
            if 2 * elapsed + period >= min(max_age, len(plan.actions) * period):
                raise TimeoutError(f'只读序列预检耗时 {elapsed * 1000:.1f} ms，无法及时接续，拒绝使能')
        finally:
            probe.disconnect()

    # 退出时先断开设备，再回收后台请求。工作线程从不持有机械臂或相机。
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='remote-plan') as pool:
        arm = rollout._open_arm(config, read_only=not execute)
        try:
            active = pending = None
            next_tick = time.monotonic()
            while len(actions) < steps:
                time.sleep(max(0, next_tick - time.monotonic()))
                now = time.monotonic()
                if execute and active is not None and now >= active.deadline(period, max_age):
                    if pending is None or not pending.done() or pending.result().received >= active.deadline(period, max_age):
                        raise TimeoutError('本地动作序列已过期，已停止下发')
                if pending is not None and (pending.done() or active is None):
                    # 首批或只读模式耗尽后可等待；真机连续控制不阻塞等网络。
                    if execute:
                        remaining = min(size * period, max_age) - (now - submitted)
                        if remaining <= 0:
                            raise TimeoutError('首批动作返回过晚，已停止下发')
                        try:
                            active = pending.result(timeout=remaining)
                        except TimeoutError as exc:
                            raise TimeoutError('动作序列超时，已停止下发') from exc
                    else:
                        active = pending.result()
                    pending = None
                    latencies.append(round((active.received - active.sampled) * 1000, 3))
                    if active.received >= active.deadline(period, max_age):
                        stale += 1
                    # 只读分析从接收时开始模拟；真机始终按原始采样时间选取动作。
                    origin = active.sampled if execute else active.received
                    last_index = -1

                sampled = time.monotonic()
                raw = arm.get_observation()
                now = time.monotonic()
                if active is None:
                    submitted = sampled
                    pending = pool.submit(request, sampled, rollout._from_raw(raw, config, names))
                    continue

                deadline = active.deadline(period, max_age) if execute else origin + len(active.actions) * period
                index = max(last_index + 1, int((now - origin) / period))
                if index >= len(active.actions) or now >= deadline:
                    if execute:
                        raise TimeoutError('动作序列耗尽或过期，已停止下发')
                    active = None
                    continue

                current = np.array([raw[f'{name}.pos'] for name in names], dtype=float)
                target = rollout._clip(active.actions[index], current, safety)
                safety.check(target, current)
                sent_at = time.monotonic()
                if execute:
                    if sent_at >= deadline or sent_at - sampled >= max_age:
                        raise TimeoutError('采样或动作序列已过期，拒绝下发')
                    arm.send_action({f'{name}.pos': float(value) for name, value in zip(names, target)})
                actions.append(target.tolist())
                ages.append(round((sent_at - active.sampled) * 1000, 3))
                last_index = index
                next_tick = sent_at + period
                # 同时只允许一个在途请求；新计划取代旧计划，绝不排队回放。
                if (pending is None and len(actions) < steps
                        and next_tick + (steps - len(actions) - 1) * period >= deadline
                        and now + period >= origin + (deadline - origin) / 2):
                    submitted = sampled
                    pending = pool.submit(request, sampled, rollout._from_raw(raw, config, names))
        finally:
            arm.disconnect()
        if getattr(arm, 'disable_failed', False):
            raise RuntimeError('从臂失能失败，请立即检查设备状态')

    return {'camera_aliases': {}, 'mode': 'remote', 'async_enabled': True, 'steps': len(actions),
            'actions': actions, 'latencies': latencies, 'action_age_ms': ages, 'stale_chunks': stale,
            'executed': execute}
