"""Two isolated Studio homes, loopback TLS only. Never contact a real SSH server."""
import base64
import shutil
import socket
import subprocess
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.services import ssh_pairing as ssh


URL = '/api/inference/pairing/'
ORIGIN = {'origin': 'http://127.0.0.1:8765'}


def public(value):
    blob = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([value]) * 32
    return 'ssh-ed25519 ' + base64.b64encode(blob).decode()


def test_only_private_networks_allowed():
    for ip in ('127.0.0.1', '0.0.0.0', 'example.org', '169.254.169.254', '8.8.8.8', '::1'):
        with pytest.raises(ValueError):
            ssh._address(ip)
    assert ssh._address('192.168.10.1') == '192.168.10.1'


def test_pairing_permissions_and_invalid_input(tmp_path):
    app = create_app(SimpleNamespace(runner=SimpleNamespace(shutdown=lambda: None)))
    app.state.connection.pairing = ssh.Pairing(tmp_path)
    with TestClient(app, base_url='http://127.0.0.1:8765', client=('127.0.0.1', 50001)) as api:
        assert api.post(URL + 'status', json={}).status_code == 403
        assert api.post(URL + 'status', json={}, headers={'origin': 'https://example.org'}).status_code == 403
        assert api.post(URL + 'invite', json={'address': '0.0.0.0'}, headers=ORIGIN).status_code == 400
        assert api.post(URL + 'invite', json={'address': '10.0.0.1', 'ssh_port': 0}, headers=ORIGIN).status_code == 422
        res = api.post(URL + 'join', json={'code': 'private-thing'}, headers=ORIGIN)
        assert res.status_code == 400 and 'private-thing' not in res.text
        assert api.post(URL + 'status', json={}, headers=ORIGIN).json()['active'] is False
        assert api.post(URL + 'approve', json={'fingerprint': 'stale'}, headers=ORIGIN).status_code == 400
    assert not (tmp_path / '.ssh').exists()


def test_approval_never_overwrites_other_keys(tmp_path):
    path = tmp_path / '.ssh'
    path.mkdir(mode=0o700)
    auth = path / 'authorized_keys'
    auth.write_text('existing-key')
    auth.chmod(0o600)
    key = public(1)
    ssh._authorize(tmp_path, key, 9321)
    ssh._authorize(tmp_path, key, 9321)
    content = auth.read_text()
    assert content.startswith('existing-key\nrestrict,port-forwarding,')
    assert 'permitopen="127.0.0.1:9321"' in content and 'command="/bin/false"' in content
    assert content.count(key) == 1
    with pytest.raises(ValueError):
        ssh._authorize(tmp_path, key + '\n' + public(2), 9321)
    with pytest.raises(ValueError):
        ssh._authorize(tmp_path, key, 9100)
    auth.rename(path / 'other')
    auth.symlink_to(path / 'other')
    with pytest.raises(ValueError):
        ssh._authorize(tmp_path, public(2), 9321)
    assert auth.read_text() == content


@pytest.fixture
def pair(tmp_path, monkeypatch):
    if not shutil.which('openssl') or not shutil.which('ssh-keygen'):
        pytest.skip('requires openssl and ssh-keygen')
    a, b = tmp_path / 'server', tmp_path / 'host'
    a.mkdir()
    b.mkdir()
    fake = a / 'fake.pub'
    fake.write_text(public(9))
    monkeypatch.setattr(ssh, 'HOST_KEY', fake)
    monkeypatch.setattr(ssh, 'pwd', SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name='robot')))
    monkeypatch.setattr(ssh, '_address', lambda value: '127.0.0.1')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        monkeypatch.setattr(ssh, 'PAIR_PORT', s.getsockname()[1])
    server, host = ssh.Pairing(a), ssh.Pairing(b)
    try:
        yield server, host
    finally:
        server.cancel()


def test_real_loopback_certificate_and_public_key_exchange(pair):
    server, host = pair
    invite = server.invite('127.0.0.1', 2222, 9000)
    assert invite['active'] and 'code' not in server.status()
    code = invite['code']
    parts = code.split('.')
    parts[2] = 'x' * 43
    with pytest.raises((OSError, ValueError)):
        host.join('.'.join(parts), 9000)
    assert not server.status()['fingerprint']
    with pytest.raises(ValueError, match='不一致'):
        host.join(code, 9001)
    assert not server.status()['fingerprint']
    result = host.join(code, 9000)
    assert result['target'] == 'robot@127.0.0.1:2222'
    assert result['server_fingerprint'] == ssh.fingerprint(public(9))
    assert result['fingerprint'] == server.status()['fingerprint']
    path = server.home / '.ssh' / 'authorized_keys'
    assert not path.exists()
    with pytest.raises(ValueError):
        server.approve('different')
    assert not path.exists()
    assert server.approve(result['fingerprint'])['active'] is False
    assert ssh._identity(host.home) in path.read_text()
    with pytest.raises(ValueError):
        server.approve(result['fingerprint'])
    assert ssh.pinned_options('other', host.home) == []
    opts = ssh.pinned_options(result['target'], host.home)
    assert 'IdentitiesOnly=yes' in opts
    known = ssh._known(host.home, result['target'])
    assert known.read_text() == f'[127.0.0.1]:2222 {public(9)}\n'
    # Parse the actual ssh arguments without making an outbound connection.
    if shutil.which('ssh'):
        probe = subprocess.run(['ssh', '-G', *opts, '-p', '2222', 'robot@127.0.0.1'],
                               text=True, capture_output=True, check=True)
        assert str(known) in probe.stdout


def test_cancel_expiry_and_replaced_host(pair):
    server, host = pair
    code = server.invite('127.0.0.1', 22, 9000)['code']
    server.cancel()
    with pytest.raises((OSError, ValueError)):
        host.join(code, 9000)
    assert not server.status()['active']
    server.pending = public(2)
    server.deadline = time.monotonic() - 1
    with pytest.raises(ValueError):
        server.approve(ssh.fingerprint(public(2)))
    assert not (server.home / '.ssh').exists()
    ssh._identity(host.home)
    old = ssh._known(host.home, 'robot@127.0.0.1:22')
    old.write_text('previous-host')
    code = server.invite('127.0.0.1', 22, 9000)['code']
    with pytest.raises(ValueError, match='指纹'):
        host.join(code, 9000)
    assert not server.status()['fingerprint']
    assert old.read_text() == 'previous-host'


def test_interfaces_exposes_only_ordinary_studio_login(monkeypatch):
    monkeypatch.setattr(ssh, 'pwd', SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_name='robot')))
    monkeypatch.setattr(ssh.subprocess, 'check_output', lambda *a, **kw:
                        b'[{"addr_info":[{"scope":"global","local":"192.168.1.20"}]}]')
    app = create_app(SimpleNamespace(runner=SimpleNamespace(shutdown=lambda: None)))
    with TestClient(app, base_url='http://127.0.0.1:8765', client=('127.0.0.1', 50001)) as api:
        assert api.post(URL + 'interfaces', json={}).status_code == 403
        assert api.post(URL + 'interfaces', json={}, headers=ORIGIN).json() == {
            'addresses': ['192.168.1.20'], 'username': 'robot', 'tailscale_ip': None}
        monkeypatch.setattr(ssh.pwd, 'getpwuid', lambda uid: SimpleNamespace(pw_name='root'))
        assert api.post(URL + 'interfaces', json={}, headers=ORIGIN).json()['username'] == ''
        assert not app.state.connection.pairing.status()['active']


def test_tailscale_address_identified_by_interface_not_address_range(monkeypatch):
    monkeypatch.setattr(ssh.subprocess, 'check_output', lambda *a, **kw: b'''[
        {"ifname":"eth0","addr_info":[{"scope":"global","local":"100.64.1.1"}]},
        {"ifname":"tailscale0","addr_info":[{"scope":"global","local":"100.90.1.2"}]}
    ]''')
    assert ssh.interfaces() == (['100.64.1.1', '100.90.1.2'], '100.90.1.2')
