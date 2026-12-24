"""One Studio-owned process per machine, independent of motion jobs."""
import os
import subprocess
import sys
from threading import Lock

from .ssh_pairing import Pairing, pinned_options
from ...config import load
from ...paths import CONFIG_DIR, PROJECT_ROOT
from ...remote_connection import port_number, server_args, tunnel


class Connection:
    def __init__(self):
        self._lock = Lock()
        self.pairing = Pairing()
        self._process = None
        self._role = None
        self._url = ''
        self._error = ''

    def _status(self):
        if self._process is not None and self._process.poll() is not None:
            hint = ('检查 SSH 免密登录、主机指纹和本地端口' if self._role == 'host'
                    else '检查模型、推理依赖、设备和端口')
            self._error = f'进程已退出（{self._process.returncode}），请{hint}'
            self._process = self._role = None
            self._url = ''
        return dict(running=self._process is not None, role=self._role, url=self._url, error=self._error)

    def status(self):
        with self._lock:
            return self._status()

    def start(self, body):
        with self._lock:
            if self._status()['running']:
                raise ValueError('请先停止本机已有的连接进程')
            config = load([])
            port = port_number(config.remote.server.port)
            env = os.environ.copy()
            env.pop('ILBENCH_REMOTE_TOKEN', None)
            env.pop('STUDIO_TOKEN', None)
            if body.role == 'host':
                local_port = getattr(body, 'local_port', None)
                command = tunnel(body.target, port, interactive=False, local_port=local_port)
                command[1:1] = pinned_options(body.target)
                if local_port is not None:
                    port = local_port
            else:
                token = body.token.get_secret_value()
                if not token or not token.isascii() or not token.isprintable() or ' ' in token:
                    raise ValueError('请填写不含空白的可打印 ASCII 令牌')
                if body.policy not in {p.stem for p in (CONFIG_DIR / 'policy').glob('*.yaml')}:
                    raise ValueError('请选择本地已有策略')
                args = server_args(body.policy, body.checkpoint, body.device, port)
                command = [sys.executable, '-m', 'ilbench.policy_server', *args]
                env['ILBENCH_REMOTE_TOKEN'] = token
                env['PYTHONPATH'] = str(PROJECT_ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
            try:
                self._process = subprocess.Popen(
                    command, cwd=PROJECT_ROOT, env=env, start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                raise ValueError('无法启动进程，请检查本机 SSH 或 Python 环境') from exc
            self._role = body.role
            self._url = f'http://127.0.0.1:{port}/predict'
            self._error = ''
            return self._status()

    def stop(self, role=None):
        with self._lock:
            if self._status()['running']:
                if role and self._role != role:
                    raise ValueError('角色与运行中的连接不符')
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=5)
            self._process = self._role = None
            self._url = self._error = ''
            return self._status()
