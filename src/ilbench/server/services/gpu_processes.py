"""本机 NVIDIA 计算进程。确认只适用于一次预览，不接受调用方提供的 PID。"""
import os
import secrets
import signal
import subprocess
import threading
import time
from pathlib import Path

import yaml

from ...paths import CONFIG_DIR

_lock = threading.Lock()
_pending = {}


def _usage():
    try:
        result = subprocess.run(
            ['nvidia-smi', '--query-compute-apps=pid,used_gpu_memory', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('无法查询 NVIDIA 计算进程，请检查 nvidia-smi 和显卡驱动') from exc
    totals = {}
    for line in result.stdout.splitlines():
        pid, _, mib = line.partition(',')
        if pid.strip().isdigit() and mib.strip().isdigit():
            totals[int(pid)] = totals.get(int(pid), 0) + int(mib)
    return totals


def _identity(pid):
    proc = Path('/proc') / str(pid)
    try:
        # comm 可能包含空格及括号，starttime 为 stat 第 22 列。
        tail = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        if pid <= 1 or proc.stat().st_uid != os.getuid():
            return None
        name = (proc / 'exe').resolve(strict=True).name
        if name.lower() in {'xorg', 'xwayland', 'gnome-shell', 'kwin_wayland', 'systemd'}:
            return None
        return name, tail[19]
    except (OSError, IndexError, UnicodeError):
        return None


def _ancestors():
    pid = os.getpid()
    protected = set()
    while pid > 1 and pid not in protected:
        protected.add(pid)
        pid = int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[1])
    return protected


def preview():
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal') or os.getuid() == 0:
        raise ValueError('请使用支持 pidfd 的 Linux 普通用户运行工作台')
    threshold = yaml.safe_load((CONFIG_DIR / 'recommend/default.yaml').read_text())['gpu_cleanup_min_mib']
    if type(threshold) is not int or threshold < 1:
        raise ValueError('gpu_cleanup_min_mib 必须为正整数')
    protected = _ancestors()
    selected, rows = {}, []
    for pid, mib in sorted(_usage().items()):
        if pid in protected or mib < threshold:
            continue
        identity = _identity(pid)
        if identity:
            selected[pid] = identity
            rows.append({'pid': pid, 'name': identity[0], 'mib': mib})
    ticket = secrets.token_urlsafe(24)
    with _lock:
        _pending.clear()
        if selected:
            _pending[ticket] = time.monotonic() + 60, threshold, selected
    return {'ticket': ticket, 'threshold': threshold, 'processes': rows}


def terminate(ticket):
    with _lock:
        snapshot = _pending.pop(ticket, None)
    if not snapshot or time.monotonic() > snapshot[0]:
        raise ValueError('确认已失效，请重新查看 GPU 进程')
    _, threshold, selected = snapshot
    usage = _usage()
    sent, skipped = [], []
    for pid, identity in selected.items():
        try:
            fd = os.pidfd_open(pid)
            try:
                if usage.get(pid, 0) < threshold or _identity(pid) != identity:
                    skipped.append(pid)
                    continue
                signal.pidfd_send_signal(fd, signal.SIGTERM)
                sent.append(pid)
            finally:
                os.close(fd)
        except OSError:
            skipped.append(pid)
    return {'sent': sent, 'skipped': skipped}
