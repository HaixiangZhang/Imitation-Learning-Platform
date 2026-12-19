from __future__ import annotations

import logging
import threading
import time

from .frames import FrameBus

logger = logging.getLogger(__name__)


class LocalCameraSource:
    """OpenCV 相机采集线程，按预览帧率编码 JPEG 后写入帧总线。"""

    def __init__(
        self,
        name: str,
        device: dict,
        bus: FrameBus,
        fps: float = 10.0,
        quality: int = 60,
        max_width: int = 960,
        sink=None,
    ):
        self.name = name
        self.device = device
        self.bus = bus
        self.fps = fps
        self.quality = quality
        self.max_width = max_width
        self.sink = sink
        self.state = 'idle'
        self.message = ''
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f'camera-{self.name}', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                self.state = 'error'
                self.message = f'相机 {self.name} 预览线程尚未释放设备，请稍后重试或检查 USB 连接'
                raise ValueError(self.message)
            self._thread = None
        self.state = 'idle'
        self.message = ''

    def _run(self) -> None:
        try:
            import cv2
        except ImportError as exc:
            self.state = 'error'
            self.message = f'opencv unavailable: {exc}'
            return

        interval = 1.0 / self.fps if self.fps > 0 else 0.1
        while not self._stop.is_set():
            capture = self._open(cv2)
            if capture is None:
                self.state = 'error'
                self.message = 'cannot open camera (device may be busy)'
                self._stop.wait(2.0)
                continue
            self.state = 'streaming'
            self.message = ''
            try:
                while not self._stop.is_set():
                    started = time.perf_counter()
                    try:
                        ok, image = capture.read()
                    except cv2.error as exc:
                        self.state = 'error'
                        self.message = f'相机 {self.name} 读取失败，正在重试：{exc}'
                        break
                    if not ok or image is None:
                        self.state = 'error'
                        self.message = 'camera read failed'
                        break
                    self._publish(cv2, image)
                    remaining = interval - (time.perf_counter() - started)
                    self._stop.wait(max(0.0, remaining))
            finally:
                capture.release()
            self._stop.wait(1.0)
        self.state = 'idle'

    def _open(self, cv2):
        target = self.device.get('index_or_path')
        if isinstance(target, str) and target.isdigit():
            target = int(target)
        backend = self.device.get('backend')
        try:
            capture = cv2.VideoCapture(target, backend) if backend else cv2.VideoCapture(target)
        except Exception as exc:
            logger.warning('open camera %s failed: %s', target, exc)
            return None
        try:
            if not capture.isOpened():
                capture.release()
                return None
            if self.device.get('width'):
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, int(self.device['width']))
            if self.device.get('height'):
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, int(self.device['height']))
            if self.device.get('fps'):
                capture.set(cv2.CAP_PROP_FPS, float(self.device['fps']))
        except Exception as exc:
            capture.release()
            logger.warning('configure camera %s failed: %s', target, exc)
            return None
        return capture

    def _publish(self, cv2, image) -> None:
        height, width = image.shape[:2]
        if self.max_width and width > self.max_width:
            scale = self.max_width / width
            image = cv2.resize(image, (self.max_width, int(height * scale)), interpolation=cv2.INTER_AREA)
            height, width = image.shape[:2]
        ok, buffer = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            return
        data = buffer.tobytes()
        frame = self.bus.publish(self.name, data, width, height, source='local')
        if self.sink is not None:
            try:
                self.sink(frame)
            except Exception as exc:  # 转发失败不影响本地预览
                logger.warning('frame sink failed: %s', exc)
        return frame
