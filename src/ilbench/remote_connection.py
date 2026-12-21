"""Shared launch arguments for the two ends of a loopback-only policy connection."""
import json
import re

from .paths import resolve_path


def port_number(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('remote.server.port 必须为 1 至 65535')
    return port


def tunnel(target, port, *, interactive=True):
    if not re.fullmatch(r'(?:[\w.][\w.-]*@)?[\w][\w.-]*', target, re.ASCII):
        raise ValueError('请填写 SSH 主机别名或 user@host')
    port_number(port)
    options = [] if interactive else ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes']
    return ['ssh', '-N', '-T', '-S', 'none', '-o', 'ExitOnForwardFailure=yes', *options,
            '-L', f'127.0.0.1:{port}:127.0.0.1:{port}', target]


def server_args(policy: str, checkpoint: str, device: str, port: int):
    if not re.fullmatch('[a-zA-Z0-9_-]+', policy) or device not in ('cpu', 'cuda'):
        raise ValueError('请检查策略和设备')
    path = resolve_path(checkpoint)
    if (not checkpoint.strip() or '\x00' in checkpoint or
            not (path.is_file() if policy == 'bc' else (path / 'config.json').is_file())):
        raise ValueError('请选择可用的本地 BC 权重或 pretrained_model 目录')
    return [f'policy={policy}', 'inference.checkpoint=' + json.dumps(str(path), ensure_ascii=False),
            f'inference.device={device}', 'remote.server.host=127.0.0.1',
            f'remote.server.port={port_number(port)}']
