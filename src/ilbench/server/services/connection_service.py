"""One Studio-owned process per machine, independent of motion jobs."""
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Lock, Thread

from .ssh_pairing import Pairing, pinned_options
from ...config import load
from ...paths import CONFIG_DIR, PROJECT_ROOT
from ...remote_connection import port_number, server_args, tunnel


def _owns_listener(pid: int, port: int) -> bool | None:
    """Check the child's own loopback listener, never a previous process on the port."""
    proc = Path('/proc') / str(pid)
    address = f'{int.from_bytes(socket.inet_aton("127.0.0.1"), sys.byteorder):08X}:{port:04X}'
    try:
        with (proc / 'net/tcp').open() as table:
            for line in table:
                fields = line.split()
                if len(fields) > 9 and fields[1] == address and fields[3] == '0A':  # TCP_LISTEN
                    inode = fields[9]
                    break
            else:
                return False
        for fd in (proc / 'fd').iterdir():
            try:
                if os.readlink(fd) == f'socket:[{inode}]':
                    return True
            except FileNotFoundError:
                continue
        return False
    except OSError:
        return None


def _responding(port: int) -> bool:
    # The policy app is created after loading the model. Check its authentication
    # challenge without retaining a token or issuing a prediction.
    client = HTTPConnection('127.0.0.1', port, timeout=0.5)
    try:
        client.request('GET', '/health')
        response = client.getresponse()
        return response.status == 401 and response.getheader('content-type', '').startswith('application/json')
    except (OSError, HTTPException):
        return False
    finally:
        client.close()


class _SshFailure(Thread):
    """Drain stderr without storing or returning remote text, paths or identities."""
    _hints = (
        (b'kex_exchange_identification', 'SSH 握手中断，请检查网络路由、代理和 SSH 端口。跨网段可使用服务器的 Tailscale 地址'),
        (b'host identification has changed', '服务器指纹发生变化，请联系服务器管理员核实身份'),
        (b'host key verification failed', 'SSH 主机指纹校验失败，请核对目标地址和配对记录'),
        (b'permission denied', 'SSH 登录被拒绝，请核对用户名和公钥授权'),
        (b'address already in use', '本地转发端口被占用，请更换本地端口'),
        (b'connection refused', 'SSH 连接被拒绝，请确认服务器已启动 SSH 服务并核对登录端口'),
        (b'could not resolve hostname', '无法解析 SSH 主机名，请检查地址或 SSH 别名'),
        (b'no route to host', '无法到达服务器，请检查局域网或 Tailscale 路由'),
        (b'timed out', 'SSH 连接超时，请检查网络、代理和 SSH 端口'),
    )

    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream = stream
        self.hint = ''

    def run(self):
        with self.stream:
            for line in iter(lambda: self.stream.readline(2048), b''):
                if not self.hint:
                    text = line.lower()
                    self.hint = next((hint for pattern, hint in self._hints if pattern in text), '')


class Connection:
    def __init__(self):
        self._lock = Lock()
        self.pairing = Pairing()
        self._process = None
        self._role = None
        self._url = ''
        self._error = ''
        self._port = 0
        self._diagnostic = None

    def _status(self, *, probe=False):
        if self._process is not None and self._process.poll() is not None:
            hint = ('检查 SSH 免密登录、主机指纹和本地端口' if self._role == 'host'
                    else '检查模型、推理依赖、设备和端口')
            self._error = f'进程已退出（{self._process.returncode}），请{hint}'
            if self._diagnostic:
                self._diagnostic.join(timeout=0.2)
                if self._diagnostic.hint:
                    self._error = f'{self._diagnostic.hint}（SSH 退出码 {self._process.returncode}）'
                self._diagnostic = None
            self._process = self._role = None
            self._url = ''
        running = self._process is not None
        ready = False
        if probe and running:
            listening = _owns_listener(self._process.pid, self._port)
            if listening is None:
                ready = None
            elif listening:
                ready = self._role == 'host' or _responding(self._port)
            if self._process.poll() is not None:
                return self._status()
        return dict(running=running, ready=ready, role=self._role, url=self._url, error=self._error)

    def status(self):
        with self._lock:
            return self._status(probe=True)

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
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE if body.role == 'host' else subprocess.DEVNULL,
                )
            except OSError as exc:
                raise ValueError('无法启动进程，请检查本机 SSH 或 Python 环境') from exc
            if body.role == 'host' and self._process.stderr is not None:
                self._diagnostic = _SshFailure(self._process.stderr)
                self._diagnostic.start()
            self._port = port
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
            self._diagnostic = None
            self._url = self._error = ''
            return self._status()
