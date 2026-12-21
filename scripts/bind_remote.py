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
    parser.add_argument('target', help='user@host 或 SSH 别名')
    args = parser.parse_args()
    port = load([]).remote.server.port
    try:
        command = tunnel(args.target, port)
        print(f'连接后在 ILBench 使用 http://127.0.0.1:{port}/predict ，Ctrl+C 断开', flush=True)
        os.execvp(command[0], command)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
