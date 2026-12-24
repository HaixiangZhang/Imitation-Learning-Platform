import os
import runpy
import sys

import pytest

from ilbench.config import load
from ilbench.paths import PROJECT_ROOT
from ilbench.remote_connection import tunnel


def test_loopback_only_ssh():
    command = tunnel('user@gpu-host', 9010)
    assert command[-2:] == ['127.0.0.1:9010:127.0.0.1:9010', 'user@gpu-host']
    assert 'ExitOnForwardFailure=yes' in command and '-N' in command
    for host in ('-V', 'host;id', '', 'host foo'):
        with pytest.raises(ValueError):
            tunnel(host, 9010)
    with pytest.raises(ValueError):
        tunnel('host', 65536)


def test_ssh_alias_inherits_its_port_unless_explicit():
    inherited = tunnel('lab-gpu', 9000, local_port=1)
    assert '-p' not in inherited
    assert inherited[-3:] == ['-L', '127.0.0.1:1:127.0.0.1:9000', 'lab-gpu']
    explicit = tunnel('lab-gpu:65535', 9000, local_port=65535)
    assert explicit[-5:] == ['-p', '65535', '-L', '127.0.0.1:65535:127.0.0.1:9000', 'lab-gpu']
    assert 'StrictHostKeyChecking=yes' in explicit and 'BatchMode=yes' not in explicit


@pytest.mark.parametrize('target', [
    'host:', 'host:0', 'host:65536', 'host:-1', 'host:２２', 'host:22:23',
    'user@host:22 -L', 'user@host:22\n', '-p:22', 'user@-gpu:22', 'user@@gpu:22',
])
def test_reject_invalid_ssh_port_or_host(target):
    with pytest.raises(ValueError):
        tunnel(target, 9010)


@pytest.mark.parametrize('value', [True, 0, -1, 65536, '22', 23.0])
def test_reject_invalid_local_port(value):
    with pytest.raises(ValueError, match='local_port'):
        tunnel('user@host:22', 9010, local_port=value)


@pytest.mark.parametrize('local', [None, 19345])
def test_bind_script_prints_forwarded_url_only(monkeypatch, capsys, local):
    remote = load([]).remote.server.port
    argv = ['bind_remote.py', 'user@gpu:2200']
    if local is not None:
        argv.extend(['--local-port', str(local)])
    monkeypatch.setattr(sys, 'argv', argv)
    commands = []
    monkeypatch.setattr(os, 'execvp', lambda file, args: commands.append((file, args)))
    runpy.run_path(str(PROJECT_ROOT / 'scripts/bind_remote.py'))['main']()
    port = local if local is not None else remote
    assert commands == [('ssh', tunnel('user@gpu:2200', remote, local_port=port))]
    assert f'http://127.0.0.1:{port}/predict' in capsys.readouterr().out
