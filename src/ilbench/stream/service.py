from __future__ import annotations

import asyncio
import hmac
import logging
import threading
import time
from collections import Counter
from urllib.parse import urlparse

from ..hardware.dm_arm.params import camera_devices
from .frames import FrameBus
from .remote import NullLink, create_link
from .source import LocalCameraSource

logger = logging.getLogger(__name__)

MODES = ('local', 'push')

LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}


def _local_origin(origin: str | None) -> bool:
    """无 Origin 视为非浏览器客户端（远程相机/脚本）；有 Origin 时只接受本机页面。"""
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    return parsed.scheme in {'http', 'https'} and parsed.hostname in LOOPBACK_HOSTS


class StreamService:
    """工作台视频流：本机相机预览 + 外部推流接收 + 可选的远程转发。"""

    def __init__(self, config):
        stream = config.get('stream') or {}
        self.enabled = bool(stream.get('enabled', True))
        self.mode = str(stream.get('mode', 'local'))
        if self.mode not in MODES:
            raise ValueError(f'stream.mode must be one of {MODES}')
        self.fps = float(stream.get('fps') or 10)
        self.quality = int(stream.get('quality') or 60)
        self.max_width = int(stream.get('max_width') or 960)
        self.max_frame_bytes = int(stream.get('max_frame_bytes') or 2_000_000)
        self.ingest_token = str(stream.get('ingest_token') or '')
        if self.fps <= 0:
            raise ValueError('stream.fps must be positive')
        if not 1 <= self.quality <= 95:
            raise ValueError('stream.quality must be in [1, 95]')
        if self.max_width < 0:
            raise ValueError('stream.max_width must be >= 0')
        if self.max_frame_bytes <= 0:
            raise ValueError('stream.max_frame_bytes must be positive')

        self.cameras = camera_devices(config)
        self.bus = FrameBus()
        self._lock = threading.RLock()
        self._sources: dict[str, LocalCameraSource] = {}
        self._viewers: Counter = Counter()
        self.remote_error = ''
        try:
            self.link = create_link(stream.get('remote'))
        except ValueError as exc:
            self.link = NullLink()
            self.remote_error = str(exc)

    @classmethod
    def from_project_config(cls) -> 'StreamService':
        from ..config import load

        return cls(load([]))

    def info(self) -> dict:
        now = time.time()
        cameras = []
        for name, device in self.cameras.items():
            source = self._sources.get(name)
            frame = self.bus.latest(name)
            if source is not None:
                state, message = source.state, source.message
            else:
                state = 'waiting' if self.mode == 'push' else 'idle'
                message = ''
            cameras.append(
                {
                    'name': name,
                    'device': device.get('index_or_path'),
                    'width': int(device.get('width') or 0),
                    'height': int(device.get('height') or 0),
                    'fps': float(device.get('fps') or 0),
                    'state': state,
                    'message': message,
                    'frames': self.bus.count(name),
                    'last_frame_age': round(now - frame.timestamp, 2) if frame else None,
                    'viewers': self._viewers.get(name, 0),
                }
            )
        return {
            'enabled': self.enabled,
            'mode': self.mode,
            'transport': 'mjpeg',
            'fps': self.fps,
            'max_width': self.max_width,
            'remote': {
                'enabled': self.link.enabled,
                'push_url': getattr(self.link, 'url', ''),
                'error': self.remote_error,
            },
            'ingest': {
                'enabled': True,
                'token_required': bool(self.ingest_token),
                'warning': ''
                if self.ingest_token
                else 'stream.ingest_token 为空：仅接受本机 Origin 或非浏览器客户端（无 Origin）推流；远程推送请设置 token',
            },
            'cameras': cameras,
        }

    def reload_cameras(self) -> None:
        """重新读取 camera.devices，绑定/解绑或保存配置后同步预览列表。

        已从配置移除的相机会停止本地采集源并清空观看计数，避免预览画面残留。
        配置暂时不可用时保留原列表，不中断已有预览。
        """
        from ..config import load

        try:
            cameras = camera_devices(load([]))
        except Exception as exc:
            logger.warning('reload camera.devices failed: %s', exc)
            return
        with self._lock:
            removed = [name for name in self._sources if name not in cameras]
            sources = [self._sources.pop(name) for name in removed]
            for name in removed:
                self._viewers.pop(name, None)
            self.cameras = cameras
        for source in sources:
            source.stop()

    def ensure(self, camera: str) -> None:
        self._validate(camera)
        if self.mode != 'local':
            return
        with self._lock:
            if camera in self._sources:
                return
            device = self.cameras[camera]
            source = LocalCameraSource(
                camera,
                device,
                self.bus,
                fps=self.fps,
                quality=self.quality,
                max_width=self.max_width,
                sink=lambda frame, name=camera: self._forward(name, frame),
            )
            source.start()
            self._sources[camera] = source

    def add_viewer(self, camera: str) -> None:
        self.ensure(camera)
        with self._lock:
            self._viewers[camera] += 1

    def remove_viewer(self, camera: str) -> None:
        with self._lock:
            self._viewers[camera] = max(0, self._viewers.get(camera, 0) - 1)
            idle = self._viewers[camera] == 0 and self.mode == 'local'
            source = self._sources.pop(camera, None) if idle else None
        if source is not None:
            source.stop()

    def snapshot(self, camera: str) -> bytes | None:
        self._validate(camera)
        frame = self.bus.latest(camera)
        return frame.data if frame else None

    def ingest(self, camera: str, data: bytes, token: str | None = None, origin: str | None = None) -> dict:
        self._validate(camera)
        if self.ingest_token:
            if not hmac.compare_digest(token or '', self.ingest_token):
                raise ValueError('invalid stream token')
        elif not _local_origin(origin):
            raise ValueError(
                f'stream.ingest_token is empty; non-local origin {origin!r} cannot push frames. '
                'Set stream.ingest_token to allow remote push.'
            )
        if not data:
            raise ValueError('empty frame')
        if len(data) > self.max_frame_bytes:
            raise ValueError('frame exceeds stream.max_frame_bytes')
        if not data.startswith(b'\xff\xd8'):
            raise ValueError('frame must be JPEG data')
        frame = self.bus.publish(camera, data, source='remote')
        return {'ok': True, 'camera': camera, 'bytes': len(data), 'seq': frame.seq}

    async def mjpeg(self, camera: str, request):
        self.add_viewer(camera)
        interval = 1.0 / max(self.fps, 1.0)
        last_seq = 0
        try:
            while True:
                if await request.is_disconnected():
                    break
                frame = self.bus.latest(camera)
                if frame is not None and frame.seq != last_seq:
                    last_seq = frame.seq
                    yield (
                        b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '
                        + str(len(frame.data)).encode()
                        + b'\r\n\r\n'
                        + frame.data
                        + b'\r\n'
                    )
                await asyncio.sleep(interval)
        finally:
            self.remove_viewer(camera)

    def stop(self) -> None:
        with self._lock:
            sources = list(self._sources.values())
            self._sources.clear()
            self._viewers.clear()
        for source in sources:
            source.stop()

    def close(self) -> None:
        self.stop()
        self.link.close()

    def _validate(self, camera: str) -> None:
        if not self.enabled:
            raise ValueError('stream is disabled')
        if camera not in self.cameras:
            raise ValueError(f'unknown camera: {camera}')

    def _forward(self, camera: str, frame) -> None:
        if self.link.enabled:
            self.link.send(camera, frame.data, frame.width, frame.height, frame.timestamp)
