import logging
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

from ...paths import PROJECT_ROOT

logger = logging.getLogger('ilbench.server.runner')

# 子进程收到 SIGTERM 后的等待上限；超时升级为 SIGKILL。
TERMINATE_TIMEOUT = 5.0
POLL_INTERVAL = 0.05


class Runner:
    def __init__(self):
        self._active: dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()
        self._cleanup = threading.Lock()

    def start(self, job: dict, folder: Path, on_exit, *, remote_token: str | None = None) -> None:
        with self._lock:
            if self._active:
                raise ValueError('Another job is running; stop or wait first')
            env = dict(os.environ)
            env.pop('ILBENCH_REMOTE_TOKEN', None)
            env.pop('ILBENCH_RECORD_JOB', None)
            if job.get('record_control'):
                env['ILBENCH_RECORD_JOB'] = str(folder.resolve())
            if remote_token is not None:
                env['ILBENCH_REMOTE_TOKEN'] = remote_token
            env['PYTHONPATH'] = str(PROJECT_ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
            with (folder / 'console.log').open('w') as log:
                process = subprocess.Popen(
                    job['command'],
                    cwd=PROJECT_ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                )
            self._active[job['id']] = process
        threading.Thread(target=self._wait, args=(job, process, on_exit), daemon=True).start()

    def _wait(self, job: dict, process: subprocess.Popen, on_exit) -> None:
        code = process.wait()
        # 即使主进程自行退出，也要先清理同会话内的后台进程。
        self._terminate(job['id'], process, TERMINATE_TIMEOUT)
        # 完成记录落盘前仍占用作业槽，防止删除后被回调重新创建。
        try:
            on_exit(job, code)
        finally:
            with self._lock:
                self._active.pop(job['id'], None)

    def stop(self, ident: str, timeout: float = TERMINATE_TIMEOUT) -> None:
        with self._lock:
            process = self._active.get(ident)
        if process is None:
            raise KeyError(ident)
        self._terminate(ident, process, timeout)

    def shutdown(self, timeout: float = TERMINATE_TIMEOUT) -> None:
        """服务退出时收尾所有子进程：先 SIGTERM，超时后 SIGKILL，并记录 exit code。"""
        with self._lock:
            active = list(self._active.items())
        if active:
            logger.info('stopping %d running job(s) on shutdown', len(active))
        for ident, process in active:
            self._terminate(ident, process, timeout)

    def is_active(self, ident: str) -> bool:
        with self._lock:
            return ident in self._active

    def _terminate(self, ident: str, process: subprocess.Popen, timeout: float) -> None:
        with self._cleanup:
            with self._lock:
                if self._active.get(ident) is not process:
                    return
            self._stop_group(ident, process, timeout)

    def _stop_group(self, ident: str, process: subprocess.Popen, timeout: float) -> None:
        if self._group_exited(process):
            logger.info('job %s already exited with code %s', ident, process.returncode)
            return
        self._signal(process, signal.SIGTERM)
        if not self._wait_exit(process, timeout):
            logger.warning('job %s ignored SIGTERM for %.1fs; sending SIGKILL', ident, timeout)
            self._signal(process, signal.SIGKILL)
            self._wait_exit(process, timeout)
        logger.info('job %s stopped with exit code %s', ident, process.returncode)

    @staticmethod
    def _signal(process: subprocess.Popen, sig: int) -> None:
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                process.send_signal(sig)
            except ProcessLookupError:
                pass

    @staticmethod
    def _wait_exit(process: subprocess.Popen, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if Runner._group_exited(process):
                return True
            time.sleep(POLL_INTERVAL)
        return Runner._group_exited(process)

    @staticmethod
    def _group_exited(process: subprocess.Popen) -> bool:
        if process.poll() is None:
            return False
        # 父进程收到 TERM 后可能先退出，子进程仍在持有设备。
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False
