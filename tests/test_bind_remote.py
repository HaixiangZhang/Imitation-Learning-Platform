import runpy

import pytest

from ilbench.paths import PROJECT_ROOT


def test_loopback_only_ssh():
    tunnel = runpy.run_path(str(PROJECT_ROOT / 'scripts/bind_remote.py'))['tunnel']
    command = tunnel('user@gpu-host', 9010)
    assert command[-2:] == ['127.0.0.1:9010:127.0.0.1:9010', 'user@gpu-host']
    assert 'ExitOnForwardFailure=yes' in command and '-N' in command
    for host in ('-V', 'host;id', '', 'host foo'):
        with pytest.raises(ValueError):
            tunnel(host, 9010)
    with pytest.raises(ValueError):
        tunnel('host', 65536)
