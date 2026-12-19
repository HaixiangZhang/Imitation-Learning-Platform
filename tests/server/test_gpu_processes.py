from types import SimpleNamespace

import pytest

from ilbench.server.services import gpu_processes as gpu


def test_compute_only_threshold_recheck_and_one_time_confirmation(monkeypatch):
    sent = []
    identities = {i: ('python', str(i)) for i in (3, 4, 5, 6, 7)}
    monkeypatch.setattr(gpu, '_ancestors', lambda: {3})
    monkeypatch.setattr(gpu, '_identity', identities.get)
    monkeypatch.setattr(gpu, 'os', SimpleNamespace(getuid=lambda: 1000, pidfd_open=lambda pid: pid, close=lambda fd: None))
    monkeypatch.setattr(gpu.signal, 'pidfd_send_signal', lambda fd, sig: sent.append((fd, sig)), raising=False)
    fake = SimpleNamespace(stdout='2, 9000\n3, 3000\n4, 900\n5, 512\n5, 512\n6, 4096\n7, 2024\n8, [N/A]\n')
    monkeypatch.setattr(gpu.subprocess, 'run', lambda *a, **kw: fake)
    preview = gpu.preview()
    assert [p['pid'] for p in preview['processes']] == [5, 6, 7]
    identities[6] = ('python', 'new')
    fake.stdout = '4, 9000\n5, 1024\n6, 4096\n7, 300\n'
    assert gpu.terminate(preview['ticket']) == {'sent': [5], 'skipped': [6, 7]}
    assert sent == [(5, gpu.signal.SIGTERM)]
    with pytest.raises(ValueError):
        gpu.terminate(preview['ticket'])


def test_refuse_unknown_gpu_ticket():
    with pytest.raises(ValueError):
        gpu.terminate('invalid')
