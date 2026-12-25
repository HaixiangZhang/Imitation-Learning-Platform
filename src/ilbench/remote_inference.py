"""远程推理 CLI：本机读观测 -> 远端策略服务 -> 安全裁剪 -> 可选真机下发。

dry-run 只记录动作；真机下发需要同时设置 ``inference.execute=true`` 与
``inference.confirm_execute=true``。
"""

from __future__ import annotations

import os

from . import result
from .config import load
from .hub import disable
from .policies.remote_client import RemoteClient
from .runtime.rollout import run_live


def _effective_config(c):
    """启动前校验远端地址与真机确认，错误消息直接指向要改的配置项。"""
    remote = c.get('remote') or {}
    if not str(remote.get('url') or '').strip():
        raise ValueError('remote.url 未配置：请在 configs/remote/default.yaml 填入远端策略服务地址')
    if type(c.inference.execute) is not bool or type(c.inference.get('confirm_execute', False)) is not bool:
        raise ValueError('inference.execute 和 inference.confirm_execute 必须是布尔值')
    if c.inference.execute and not c.inference.get('confirm_execute'):
        raise ValueError(
            'inference.execute=true 需要同时设置 inference.confirm_execute=true 才允许真机下发'
        )
    return c


def run(c):
    disable(c)
    _effective_config(c)
    remote = c.get('remote') or {}
    timeout = float(remote.get('timeout_s', 10.0))
    if c.inference.execute:
        timeout = min(timeout, c.safety.max_action_age_s)
    client = RemoteClient(
        remote.get('url'),
        os.environ.pop('ILBENCH_REMOTE_TOKEN', str(remote.get('token') or '')),
        timeout,
    )

    with client.rollout_connection():
        return _rollout(c, client, timeout)


def _rollout(c, client, timeout):
    if c.inference.execute:
        health = client.ping()
        limit_ms = timeout * 1000
        if not health['ok'] or health['latency_ms'] >= limit_ms:
            reason = health['message'] if not health['ok'] else f"耗时 {health['latency_ms']:.1f} ms"
            hint = '请检查访问令牌' if health['status'] in (401, 403) else '请检查网络和策略服务'
            raise RuntimeError(
                f'真机预检失败，未连接机械臂。/health {reason}（时限 {limit_ms:g} ms）。'
                f'{hint}，先完成单帧预测和只读演练。'
            )

    if c.remote.get('async_enabled'):
        return run_live(client.predict_chunk, c, local=False)

    def policy_fn(observations):
        outcome = client.predict(observations)
        if not outcome['ok']:
            raise RuntimeError('远端推理失败：' + outcome['message'])
        return outcome['action']

    return run_live(policy_fn, c, local=False)


def main(argv=None):
    c = load(argv)
    try:
        run(c)
    except Exception as exc:
        result.failed(c, 'inference', exc)
        raise
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
