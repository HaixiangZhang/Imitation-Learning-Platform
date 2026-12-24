"""Shared launch arguments for the two ends of a loopback-only policy connection."""
import json
import re

from .paths import resolve_path


def port_number(port: int, name: str = 'remote.server.port') -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f'{name} 必须为 1 至 65535')
    return port


def tunnel(target: str, port: int, *, interactive: bool = True, local_port: int | None = None) -> list[str]:
    """SSH 端口只用于登录，转发两端都固定绑定到回环地址。"""
    destination, separator, ssh_port = target.partition(':')
    if not re.fullmatch(r'(?:[\w.][\w.-]*@)?\w[\w.-]*', destination, re.ASCII):
        raise ValueError('请填写 SSH 主机别名或 user@host，可附加 :端口')
    remote = port_number(port)
    local = remote if local_port is None else port_number(local_port, 'local_port')
    options = [] if interactive else ['-o', 'BatchMode=yes']
    # 没有显式端口时，保留 OpenSSH 对别名 Port 配置的解析。
    if separator:
        if not re.fullmatch(r'[0-9]{1,5}', ssh_port):
            raise ValueError('SSH 端口必须为 1 至 65535')
        options.extend(['-p', str(port_number(int(ssh_port), 'SSH 端口'))])
    return ['ssh', '-N', '-T', '-S', 'none', '-o', 'ExitOnForwardFailure=yes',
            '-o', 'StrictHostKeyChecking=yes', *options,
            '-L', f'127.0.0.1:{local}:127.0.0.1:{remote}', destination]


def server_args(policy: str, checkpoint: str, device: str, port: int):
    if not re.fullmatch('[a-zA-Z0-9_-]+', policy) or device not in ('cpu', 'cuda'):
        raise ValueError('请检查策略和设备')
    if not checkpoint.strip() or '\x00' in checkpoint:
        raise ValueError('请填写服务器上的推理权重路径')
    path = resolve_path(checkpoint)
    if policy == 'bc':
        if not path.is_file() or path.suffix != '.pt':
            raise ValueError('BC 需选择服务器上的 .pt 文件，其他模型请切换到对应策略')
    else:
        if path.name == 'train_config.json' and path.parent.name == 'pretrained_model':
            path = path.parent
        if not path.is_dir():
            raise ValueError('找不到服务器上的推理目录，请选择对应步数下的 pretrained_model 文件夹')
        if not (path / 'config.json').is_file():
            raise ValueError('推理目录缺少 config.json，请将完整的 pretrained_model 文件夹复制到服务器')
    return [f'policy={policy}', 'inference.checkpoint=' + json.dumps(str(path), ensure_ascii=False),
            f'inference.device={device}', 'remote.server.host=127.0.0.1',
            f'remote.server.port={port_number(port)}']
