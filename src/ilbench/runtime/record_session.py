"""工作台采集的进程内桥接。复用 LeRobot 已打开的从臂和相机。"""

from __future__ import annotations

from contextvars import ContextVar
from functools import wraps
import hashlib
import logging
from pathlib import Path
import signal
import sys
import threading

from .record_progress import RecordProgress
from .record_retry import run_record
from .record_control import RecordControl, RecordStopped

logger = logging.getLogger(__name__)
current_session: ContextVar[RecordSession | None] = ContextVar('record_session', default=None)
STOPPED = 75


def frame_path(folder: Path, camera: str) -> Path:
    return folder / ('preview-' + hashlib.sha256(camera.encode()).hexdigest() + '.jpg')


def recording_io(method):
    """常规控制、保持、失能均通过同一把可重入锁，避免在写总线时关闭设备。"""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        session = getattr(self, 'recording', None)
        if session is None:
            return method(self, *args, **kwargs)
        with session.lock:
            if method.__name__ == 'disconnect':
                session.preview_closed.set()
                try:
                    return method(self, *args, **kwargs)
                finally:
                    session.control.finish(self)
            if method.__name__ == 'connect':
                session.follower = self
                session.check_start()
            else:
                session.control.checkpoint(self)
                if method.__name__ == 'get_observation' and not session.control.busy:
                    session.progress.check_keys()
            return method(self, *args, **kwargs)
    return guarded


class RecordSession:
    def __init__(self, folder: Path, config):
        self.folder = folder
        self.control = RecordControl(folder, config)
        self.progress = RecordProgress(folder, config)
        self.lock = threading.RLock()
        self.follower = None
        self.stop = threading.Event()
        self.done = threading.Event()
        self.preview_closed = threading.Event()
        self.stream = config.stream
        self.frames = {}

    def check_start(self):
        if self.stop.is_set() or (self.folder / 'disable').exists():
            raise RecordStopped

    def _watch_stop(self):
        # LeRobot 在 episode 编码/保存期间可能长时间不调用从臂，也必须能失能。
        while not self.done.wait(0.03):
            if not self.stop.is_set() and not (self.folder / 'disable').exists():
                continue
            self.control.request_disable()
            with self.lock:
                if self.follower is not None and self.follower.bus is not None:
                    try:
                        self.control.checkpoint(self.follower)
                    except RecordStopped:
                        pass
                    except Exception:
                        logger.exception('采集失能失败，请检查急停和设备状态')
            return

    def _preview(self):
        # read_latest 读取相机线程的现有缓存，不消费 async_read 的下一帧通知。
        warned = set()
        while not self.done.wait(1 / self.stream.fps) and not self.preview_closed.is_set():
            follower = self.follower
            if follower is None or self.control.phase not in ('active', 'holding', 'returning'):
                continue
            for name, camera in follower.cameras.items():
                try:
                    if hasattr(camera, 'read_latest'):
                        image = camera.read_latest()
                    else:
                        image = self.frames.pop(name, None)
                    if image is not None:
                        self._publish(name, image)
                except Exception as exc:
                    if self.preview_closed.is_set():
                        return
                    if name not in warned:
                        logger.warning('采集预览 %s 暂不可用：%s', name, exc)
                        warned.add(name)

    def _publish(self, name, image):
        import cv2

        height, width = image.shape[:2]
        limit = self.stream.max_width
        if limit and width > limit:
            image = cv2.resize(image, (limit, max(1, height * limit // width)), interpolation=cv2.INTER_AREA)
        if image.ndim == 3 and str(getattr(self.follower.cameras[name], 'color_mode', 'rgb')).lower().endswith('rgb'):
            image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, self.stream.quality])
        if not ok or data.nbytes > self.stream.max_frame_bytes:
            return
        target = frame_path(self.folder, name)
        tmp = target.with_suffix('.tmp')
        tmp.write_bytes(data.tobytes())
        tmp.replace(target)

    def run(self, args: list[str]) -> int:
        from lerobot.scripts import lerobot_record

        previous = sys.argv
        token = current_session.set(self)
        workers = [threading.Thread(target=self._watch_stop, daemon=True)]
        if self.stream.enabled and self.stream.fps > 0:
            workers.append(threading.Thread(target=self._preview, daemon=True))

        def terminate(*_):
            self.control.request_disable()
            self.stop.set()

        old_handler = signal.signal(signal.SIGTERM, terminate)
        try:
            sys.argv = args[2:]
            self.check_start()
            for worker in workers:
                worker.start()
            with self.progress.observe(lerobot_record):
                run_record(lerobot_record)
            return STOPPED if self.stop.is_set() or (self.folder / 'disable').exists() else 0
        except RecordStopped:
            print('[record] 已停止采集，未完成的轨迹不作为完整演示保存。')
            return STOPPED
        finally:
            self.done.set()
            try:
                if self.follower is not None and self.follower.bus is not None:
                    self.follower.disconnect()
            finally:
                for worker in workers:
                    if worker.ident is not None:
                        worker.join(timeout=1)
                signal.signal(signal.SIGTERM, old_handler)
                current_session.reset(token)
                sys.argv = previous
                for path in self.folder.glob('preview-*'):
                    path.unlink(missing_ok=True)
