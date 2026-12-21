"""服务器端：加载可信本地模型，仅通过回环地址接收推理请求。"""
import argparse
import getpass
import os
from pathlib import Path
import sys


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from ilbench import policy_server
    from ilbench.config import load
    from ilbench.remote_connection import server_args

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True)
    parser.add_argument('--checkpoint', required=True)
    parser.add_argument('--device', choices=['cpu', 'cuda'])
    parser.add_argument('--port', type=int, help='本机监听端口，默认读取 remote.server.port')
    args = parser.parse_args()
    try:
        config = load(['policy=' + args.policy])
        command = server_args(args.policy, args.checkpoint, args.device or config.inference.device,
                              config.remote.server.port if args.port is None else args.port)
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    if not os.environ.get('ILBENCH_REMOTE_TOKEN'):
        os.environ['ILBENCH_REMOTE_TOKEN'] = getpass.getpass('推理令牌: ')
    policy_server.main(command)


if __name__ == '__main__':
    main()
