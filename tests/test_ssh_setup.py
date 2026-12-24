"""SSH helper tests use a temporary home and stub binaries, never an actual SSH server."""
import shutil
import subprocess

import pytest

from ilbench.paths import PROJECT_ROOT

pytestmark = pytest.mark.skipif(not shutil.which('bash'), reason='Bash helper')
SCRIPT = PROJECT_ROOT / 'scripts/ssh-setup.sh'


def run_cli(tmp_path, *args, stdin=''):
    env = {'PATH': f'{tmp_path}:/usr/bin:/bin', 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path)}
    for tool in ('ssh', 'ssh-keygen', 'curl'):
        binary = tmp_path / tool
        binary.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\ncat >/dev/null\n' if tool == 'ssh-keygen'
                          else '#!/bin/sh\necho "$@" >> "$HOME/calls"\n')
        binary.chmod(0o700)
    return subprocess.run(['bash', str(SCRIPT), *args], input=stdin, text=True, capture_output=True,
                          timeout=5, env=env, check=False)


@pytest.mark.parametrize('role', ['host', 'verify', 'server'])
def test_dry_run_is_offline_and_does_not_modify_ssh(tmp_path, role):
    args = [] if role == 'server' else ['-t', 'robot@gpu:2222', '-L', '9321:9245']
    result = run_cli(tmp_path, role, *args, '--dry-run')
    assert result.returncode == 0, result.stderr
    if args:
        assert '127.0.0.1:9321:127.0.0.1:9245' in result.stdout
    assert not (tmp_path / '.ssh').exists()
    assert not (tmp_path / 'calls').exists()


@pytest.mark.parametrize('args', [
    ['host', '-t', '-V'], ['verify', '-t', 'x;whoami'], ['verify', '-t', 'gpu:65536'],
    ['verify', '-t', 'gpu', '-L', '0:9000'], ['host', '-t', 'gpu', '-L', '0.0.0.0:9000:127.0.0.1:9000'],
    ['server', '--pubkey', 'ssh-ed25519 AAAA\nssh-ed25519 AAAA'], ['host', '--yes'],
])
def test_bad_arguments_rejected_before_ssh(tmp_path, args):
    assert run_cli(tmp_path, *args).returncode != 0
    assert not (tmp_path / 'calls').exists()
    assert not (tmp_path / '.ssh').exists()


def test_verify_uses_strict_ssh_without_writing_trust_or_state(tmp_path):
    result = run_cli(tmp_path, 'verify', '-t', 'robot@gpu:2222', '-L', '9321:9245')
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / 'calls').read_text().splitlines()
    assert 'StrictHostKeyChecking=yes' in calls[0] and 'BatchMode=yes' in calls[0]
    assert '-p 2222' in calls[0] and '-L 127.0.0.1:9321:127.0.0.1:9245 robot@gpu' in calls[0]
    assert '-O check' in calls[1]
    assert not (tmp_path / '.ssh').exists()
    assert not (tmp_path / 'state.conf').exists()


def test_health_does_not_expose_token_in_arguments(tmp_path):
    result = run_cli(tmp_path, 'verify', '-t', 'gpu', '-L', '9100:9000', '--health', stdin='test-only-token\n')
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / 'calls').read_text()
    assert '-H @- http://127.0.0.1:9100/health' in calls
    assert 'test-only-token' not in calls + result.stdout + result.stderr
