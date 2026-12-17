"""远程推理 CLI：本机读观测 -> 远端策略服务 -> 安全裁剪 -> 可选真机下发。

dry-run 只记录动作；真机下发需要同时设置 ``inference.execute=true`` 与
``inference.confirm_execute=true``。
"""

from __future__ import annotations

import json
import os

from . import result
from .config import load, snapshot
from .hub import disable
from .policies.remote_client import RemoteClient
from .runtime.rollout import rollout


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
    client = RemoteClient(
        remote.get('url'),
        os.environ.pop('ILBENCH_REMOTE_TOKEN', str(remote.get('token') or '')),
        float(remote.get('timeout_s') or 10.0),
    )

    def policy_fn(observations):
        outcome = client.predict(observations)
        if not outcome['ok']:
            raise RuntimeError('远端推理失败：' + outcome['message'])
        return outcome['action']

    report = rollout(
        policy_fn,
        c,
        steps=int(c.inference.max_steps),
        execute=bool(c.inference.execute),
        confirm=bool(c.inference.get('confirm_execute')),
    )
    latencies = report['latencies'] or [0.0]
    latency = sum(latencies) / len(latencies)
    summary = {'steps': report['steps'], 'latency_ms': round(latency, 3),
               'executed': report['executed']}
    result.write(
        c,
        result.payload(
            'inference',
            'success',
            f"远程推理 {report['steps']} 步，latency={latency:.3f}ms，执行={report['executed']}",
            metrics=summary,
            artifacts=[result.artifact('predictions', snapshot(c) / 'predictions.json')],
        ),
    )
    print(json.dumps(summary, ensure_ascii=False))
    return summary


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
