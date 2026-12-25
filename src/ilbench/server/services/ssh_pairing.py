"""Local Studio controls a short-lived, single-request TLS public-key exchange."""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time

from ...remote_connection import port_number

PAIR_PORT = 8767
TTL = 180
HOST_KEY = Path('/etc/ssh/ssh_host_ed25519_key.pub')
NETWORKS = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '192.168.0.0/16', '172.16.0.0/12', '100.64.0.0/10')]


def _address(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in NETWORKS):
        raise ValueError('请选择局域网或私有组网的 IPv4 地址')
    return str(ip)


def login_user() -> str:
    """Account that owns the server-side Studio process and SSH authorization."""
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return ''
    return user if user != 'root' and re.fullmatch(r'[\w.][\w.-]*', user, re.ASCII) else ''


def interfaces() -> tuple[list[str], str | None]:
    try:
        raw = subprocess.check_output(['ip', '-j', '-4', 'addr', 'show', 'up'], timeout=3, stderr=subprocess.DEVNULL)
        candidates = [(i.get('ifname'), a['local']) for i in json.loads(raw)
                      for a in i['addr_info'] if a['scope'] == 'global']
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return [], None
    result = []
    tailscale_ip = None
    for interface, value in candidates:
        try:
            ip = _address(value)
        except ValueError:
            continue
        result.append(ip)
        if interface == 'tailscale0':
            tailscale_ip = ip
    return result, tailscale_ip


def _key(value):
    """Only canonical OpenSSH Ed25519 blobs, never comments or authorized_keys options."""
    if not isinstance(value, str) or not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]{68}', value):
        raise ValueError('需要有效的 Ed25519 公钥')
    raw = base64.b64decode(value.split()[1], validate=True)
    if not raw.startswith(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'):
        raise ValueError('SSH 公钥类型不匹配')
    return value


def _read_key(path):
    return _key(' '.join(path.read_text().split()[:2]))


def fingerprint(key):
    digest = hashlib.sha256(base64.b64decode(_key(key).split()[1])).digest()
    return 'SHA256:' + base64.b64encode(digest).decode().rstrip('=')


def _private_dir(path):
    if path.is_symlink():
        raise ValueError('SSH 目录不能使用符号链接')
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError('SSH 目录必须属于当前用户且其他人不可写')
    return path


def _identity(home):
    folder = _private_dir(_private_dir(home / '.ssh') / 'ilbench')
    key = folder / 'id_ed25519'
    pub = key.with_suffix('.pub')
    if key.is_symlink() or pub.is_symlink():
        raise ValueError('拒绝使用符号链接密钥')
    if not key.exists() and not pub.exists():
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'ilbench', '-f', str(key)],
                       check=True, timeout=10, stdin=subprocess.DEVNULL, capture_output=True)
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise ValueError('请检查 ILBench 专用密钥和访问权限')
    return _read_key(pub)


def _known(home, target):
    # Fixed local filenames, independent of user supplied paths and shell expansion.
    return home / '.ssh' / 'ilbench' / hashlib.sha256(target.encode()).hexdigest()


def pinned_options(target, home=None):
    home = home or Path.home()
    known = _known(home, target)
    if known.is_symlink():
        raise ValueError('配对记录异常')
    if not known.is_file():
        return []
    return ['-F', '/dev/null', '-i', str(known.parent / 'id_ed25519'), '-o', 'IdentitiesOnly=yes',
            '-o', f'UserKnownHostsFile="{known}"', '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'HostKeyAlgorithms=ssh-ed25519', '-o', 'UpdateHostKeys=no']


def _authorize(home, key, port):
    import fcntl
    path = _private_dir(home / '.ssh') / 'authorized_keys'
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('请检查 authorized_keys 文件')
    port = port_number(port)
    opts = (f'restrict,port-forwarding,permitopen="127.0.0.1:{port}",'
            f'permitlisten="127.0.0.1:{port}",command="/bin/false"')
    entry = f'{opts} {_key(key)} ilbench-forward'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a+b') as f:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o022:
            raise ValueError('authorized_keys 权限异常')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.seek(0)
        data = f.read()
        if entry.encode() in data.splitlines():
            return
        if key.split()[1].encode() in data:
            raise ValueError('该密钥已有不同的授权，请检查原有设置')
        if data and not data.endswith(b'\n'):
            f.write(b'\n')
        f.write(entry.encode() + b'\n')


def _tls(address):
    with tempfile.TemporaryDirectory() as folder:
        crt, key = Path(folder) / 'cert.pem', Path(folder) / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-nodes', '-days', '1', '-subj', '/CN=ILBench', '-addext', f'subjectAltName=IP:{address}',
                        '-keyout', str(key), '-out', str(crt)], timeout=8, check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        return ctx, ssl.PEM_cert_to_DER_cert(crt.read_text())


def _receive(sock):
    data = b''
    deadline = time.monotonic() + 4
    while len(data) < 1024 and time.monotonic() < deadline:
        chunk = sock.recv(1024)
        if not chunk:
            break
        data += chunk
        if data.endswith(b'\n') and len(data) <= 1024:
            return json.loads(data)
    raise ValueError('配对消息无效')


def _send(sock, message):
    sock.sendall(json.dumps(message).encode() + b'\n')


class Pairing:
    """Only local approve() writes authorized_keys. A peer can submit one public key."""
    def __init__(self, home=None):
        self.home = home or Path.home()
        self.lock = threading.RLock()
        self.listener = None
        self.pending = None
        self.deadline = 0
        self.host_fingerprint = ''

    def cancel(self):
        with self.lock:
            if self.listener:
                try:
                    self.listener.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.listener.close()
            self.listener = self.pending = None
            self.deadline = 0
            return self.status()

    def status(self):
        with self.lock:
            if self.deadline and time.monotonic() >= self.deadline:
                return self.cancel()
            return dict(active=bool(self.listener or self.pending),
                        seconds=max(0, int(self.deadline - time.monotonic())),
                        server_fingerprint=self.host_fingerprint,
                        fingerprint=fingerprint(self.pending) if self.pending else '')

    def invite(self, address, ssh_port, service_port):
        address = _address(address)
        port_number(ssh_port, 'SSH port')
        port_number(service_port)
        user = login_user()
        if not user:
            raise ValueError('请使用普通 SSH 登录账号运行 Studio')
        if not HOST_KEY.is_file():
            raise ValueError('未找到 SSH 服务器 Ed25519 主机公钥，请检查 OpenSSH 服务')
        public = _read_key(HOST_KEY)
        context, der = _tls(address)
        secret = secrets.token_urlsafe(32)
        code = '.'.join(('IL1', address.replace('.', '-'), secret, base64.urlsafe_b64encode(der).decode()))
        with self.lock:
            self.cancel()
            listener = socket.socket()
            try:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind((address, PAIR_PORT))
                listener.listen(3)
                listener.settimeout(.5)
            except OSError as exc:
                listener.close()
                raise ValueError('无法监听该网卡的 8767 端口，请检查本机地址和端口占用') from exc
            self.listener = listener
            self.deadline = time.monotonic() + TTL
            self.host_fingerprint = fingerprint(public)
            self.port = port_number(service_port)
            response = dict(public=public, user=user, ssh_port=port_number(ssh_port), service_port=self.port)
            threading.Thread(target=self._serve, args=(listener, context, secret, response), daemon=True).start()
            return {**self.status(), 'code': code}

    def _serve(self, listener, context, secret, response):
        try:
            while self.listener is listener and time.monotonic() < self.deadline:
                try:
                    client, _ = listener.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                try:
                    with client:
                        client.settimeout(4)
                        with context.wrap_socket(client, server_side=True) as tls:
                            msg = _receive(tls)
                            if not hmac.compare_digest(msg['secret'], secret):
                                continue
                            public = _key(msg['public'])
                            _send(tls, response)
                            if _receive(tls) != {'accepted': True}:
                                continue
                            with self.lock:
                                if self.listener is not listener or time.monotonic() >= self.deadline:
                                    return
                                self.pending = public
                                self.listener = None
                            _send(tls, {'pending': True})
                            return
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        finally:
            listener.close()
            with self.lock:
                if self.listener is listener:
                    self.listener = None

    def approve(self, expected):
        with self.lock:
            status = self.status()
            if not self.pending or expected != status['fingerprint']:
                raise ValueError('请求已失效或指纹已变更，请重新配对')
            _authorize(self.home, self.pending, self.port)
            return self.cancel()

    def join(self, code, service_port):
        try:
            version, host, secret, cert = code.strip().split('.')
            if version != 'IL1' or not re.fullmatch(r'[\w-]{43}', secret, re.ASCII):
                raise ValueError
            address = _address(host.replace('-', '.'))
            der = base64.b64decode(cert, altchars=b'-_', validate=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_verify_locations(cadata=der)
        except (ValueError, OSError) as exc:
            raise ValueError('无效配对码，请复制完整的服务器配对码') from exc
        with self.lock, socket.create_connection((address, PAIR_PORT), timeout=5) as sock:
            with ctx.wrap_socket(sock, server_hostname=address) as tls:
                if not hmac.compare_digest(tls.getpeercert(binary_form=True), der):
                    raise ValueError('配对证书不匹配')
                public = _identity(self.home)
                _send(tls, {'secret': secret, 'public': public})
                response = _receive(tls)
                if not isinstance(response, dict) or not isinstance(response.get('user'), str) or not re.fullmatch(
                        r'[\w.][\w.-]*', response['user'], re.ASCII):
                    raise ValueError('无效的服务器身份')
                if response.get('service_port') != service_port:
                    raise ValueError('两台机器的 remote.server.port 不一致，请统一后重新配对')
                port = port_number(response.get('ssh_port'), 'SSH port')
                key = _key(response.get('public'))
                target = f"{response['user']}@{address}:{port}"
                known = _known(self.home, target)
                name = address if port == 22 else f'[{address}]:{port}'
                entry = f'{name} {key}\n'
                if known.is_symlink() or (known.exists() and known.read_text() != entry):
                    raise ValueError('与原配对主机指纹不一致，未覆盖已信任的记录')
                if not known.exists():
                    with known.open('x') as f:
                        f.write(entry)
                _send(tls, {'accepted': True})
                if _receive(tls) != {'pending': True}:
                    raise ValueError('服务器未收到申请，请重新配对')
            return dict(target=target, fingerprint=fingerprint(public), server_fingerprint=fingerprint(key))
