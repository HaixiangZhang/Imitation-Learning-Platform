import asyncio
import hmac
import json
import os
import pty
import fcntl
import signal
import struct
import subprocess
import termios
from contextlib import suppress
from urllib.parse import urlparse

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ...paths import PROJECT_ROOT

router = APIRouter(tags=['terminal'])

DEFAULT_COLS = 120
DEFAULT_ROWS = 30
MAX_CHUNK = 65536

# 只允许本机回环来源；端口另行校验，避免任意 localhost 端口的页面接管终端。
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}
DEFAULT_PORT = 8765
# 与 app.py 中 CORS 默认值保持一致：开发时 Vite 端口需要能连终端。
DEFAULT_ALLOWED_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173'


def _resize(fd: int, rows: int, cols: int) -> None:
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
    except OSError:
        pass


def _spawn():
    master, slave = pty.openpty()
    env = {**os.environ, 'PYTHONPATH': 'src', 'TERM': 'xterm-256color'}
    process = subprocess.Popen(
        [os.environ.get('SHELL') or '/bin/bash', '-l'],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=PROJECT_ROOT,
        env=env,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave)
    _resize(master, DEFAULT_ROWS, DEFAULT_COLS)
    return master, process


def _origin_port(origin: str) -> int | None:
    try:
        parsed = urlparse(origin)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
            return None
        return parsed.port or (443 if parsed.scheme == 'https' else 80)
    except ValueError:
        return None


def _allowed_ports(host_header: str) -> set[int]:
    ports: set[int] = set()
    if host_header:
        try:
            port = urlparse(host_header if '//' in host_header else f'//{host_header}').port
        except ValueError:
            port = None
        if port:
            ports.add(port)
    try:
        ports.add(int(os.environ.get('STUDIO_PORT', '') or DEFAULT_PORT))
    except ValueError:
        ports.add(DEFAULT_PORT)
    for origin in os.environ.get('STUDIO_CORS_ORIGINS', DEFAULT_ALLOWED_ORIGINS).split(','):
        try:
            host = urlparse(origin.strip()).hostname
        except ValueError:
            continue
        if host in LOOPBACK_HOSTS:
            port = _origin_port(origin.strip())
            if port:
                ports.add(port)
    return ports


def _allowed_origin(origin: str, host_header: str = '') -> bool:
    """校验完整 Origin（scheme + host + port）；空 Origin 视为非浏览器客户端。"""
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
        if parsed.scheme not in {'http', 'https'}:
            return False
        if parsed.hostname not in LOOPBACK_HOSTS:
            return False
    except ValueError:
        return False
    port = _origin_port(origin)
    return port is not None and port in _allowed_ports(host_header)


def _token_matches(token: str | None) -> bool:
    expected = os.environ.get('STUDIO_TOKEN', '')
    if not expected:
        return False
    return bool(token) and hmac.compare_digest(token, expected)


def _authorized(origin: str, host_header: str, token: str | None) -> bool:
    return _token_matches(token) or _allowed_origin(origin, host_header)


def _size(message: dict, key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(message.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


@router.websocket('/terminal/ws')
async def terminal_session(websocket: WebSocket):
    if not _authorized(
        websocket.headers.get('origin', ''),
        websocket.headers.get('host', ''),
        websocket.query_params.get('token'),
    ):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    master, process = _spawn()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def on_readable() -> None:
        try:
            chunk = os.read(master, MAX_CHUNK)
        except OSError:
            chunk = b''
        if chunk:
            queue.put_nowait(chunk)
        else:
            with suppress(ValueError):
                loop.remove_reader(master)
            queue.put_nowait(None)

    loop.add_reader(master, on_readable)

    async def pump() -> None:
        while True:
            chunk = await queue.get()
            if chunk is None:
                break
            try:
                await websocket.send_text(chunk.decode('utf-8', errors='replace'))
            except Exception:
                break

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if message.get('type') == 'input':
                os.write(master, str(message.get('data', '')).encode())
            elif message.get('type') == 'resize':
                cols = _size(message, 'cols', DEFAULT_COLS, 20, 400)
                rows = _size(message, 'rows', DEFAULT_ROWS, 5, 200)
                _resize(master, rows, cols)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        pump_task.cancel()
        with suppress(ValueError):
            loop.remove_reader(master)
        with suppress(OSError):
            os.close(master)
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
