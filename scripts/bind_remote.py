"""Forward a remote policy server to the Studio host without handling tokens."""
import argparse
import re
import subprocess
from pathlib import Path

import yaml


def tunnel(target, port):
    if not re.fullmatch(r'(?:[\w.][\w.-]*@)?[\w][\w.-]*', target, re.ASCII):
        raise ValueError('请填写 SSH 主机别名或 user@host')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('remote.server.port 必须为 1 至 65535')
    return ['ssh', '-N', '-T', '-o', 'ExitOnForwardFailure=yes', '-L',
            f'127.0.0.1:{port}:127.0.0.1:{port}', target]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', help='user@host or SSH alias')
    args = parser.parse_args()
    config = Path(__file__).resolve().parents[1] / 'configs/remote/default.yaml'
    port = yaml.safe_load(config.read_text('utf-8'))['server']['port']
    try:
        command = tunnel(args.target, port)
        print(f'连接后在 Studio 使用 http://127.0.0.1:{port}/predict ，Ctrl+C 断开', flush=True)
        return subprocess.call(command)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
