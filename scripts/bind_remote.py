"""主机端：保持只绑定回环地址的 SSH 隧道，不接触推理令牌。"""
import argparse
import os
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from ilbench.config import load
from ilbench.remote_connection import tunnel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', help='SSH 别名或 user@host，可附加 :SSH端口')
    parser.add_argument('--local-port', type=int, help='本机回环监听端口，默认与远端推理端口相同')
    args = parser.parse_args()
    port = load([]).remote.server.port
    try:
        local = port if args.local_port is None else args.local_port
        command = tunnel(args.target, port, local_port=local)
        print(f'连接后在 ILBench 使用 http://127.0.0.1:{local}/predict ，Ctrl+C 断开', flush=True)
        os.execvp(command[0], command)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
