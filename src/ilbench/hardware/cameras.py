"""相机探测与单帧测试：只做只读枚举和一次性抓帧，不长期占用设备。

枚举顺序为 ``/dev/video*`` 再加 0..9 索引；已由 ``/dev/video<N>`` 覆盖的序号
不再重复探测（V4L2 的索引 N 对应 ``/dev/videoN``）。每个候选设备打开后只读取
宽高和帧率就立刻 release，拿不到分辨率说明不是可采集节点，直接跳过。
"""

from __future__ import annotations

import base64
from pathlib import Path

VIDEO_DIR = Path('/dev')
VIDEO_GLOB = 'video*'
INDEX_RANGE = range(10)
JPEG_QUALITY = 80
READ_ATTEMPTS = 5


def _cv2():
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError(f'opencv 不可用（cv2 未安装）：{exc}') from exc
    return cv2


def _backend(cv2) -> int:
    return int(getattr(cv2, 'CAP_V4L2', 0) or 0)


def _target(device) -> int | str:
    text = str(device).strip()
    return int(text) if text.isdigit() else text


def _open(cv2, device):
    """打开设备；失败返回 None，调用方负责给出可读错误。"""
    target = _target(device)
    backend = _backend(cv2)
    try:
        capture = cv2.VideoCapture(target, backend) if backend else cv2.VideoCapture(target)
    except Exception:
        return None
    if not getattr(capture, 'isOpened', lambda: False)():
        capture.release()
        return None
    return capture


def _candidates() -> list[tuple[str, str, int | None]]:
    """返回 (id, device, index) 列表。"""
    entries: list[tuple[str, str, int | None]] = []
    covered: set[int] = set()
    for path in sorted(VIDEO_DIR.glob(VIDEO_GLOB)):
        entries.append((path.name, str(path), None))
        suffix = path.name[len('video'):]
        if suffix.isdigit():
            covered.add(int(suffix))
    for index in INDEX_RANGE:
        if index not in covered:
            entries.append((f'index{index}', str(index), index))
    return entries


def _identity(device: str) -> str:
    return str(Path(device).resolve()) if device.startswith('/') else device


def _label(device: str, index: int | None, width: int, height: int, fps: float) -> str:
    name = Path(device).name if device.startswith('/') else f'索引 {index}'
    return f'{name} {width}×{height}@{fps:g}'


def _bound(device: str, index: int | None, configured: dict) -> bool:
    values = {
        str(item.get('index_or_path')).strip()
        for item in configured.values()
        if isinstance(item, dict) and item.get('index_or_path') is not None
    }
    candidates = {device}
    if index is not None:
        candidates.add(str(index))
    return bool(values & candidates)


def _probe(cv2, device: str):
    capture = _open(cv2, device)
    if capture is None:
        return None
    try:
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = round(float(capture.get(cv2.CAP_PROP_FPS) or 0), 2)
    finally:
        capture.release()
    if width <= 0 or height <= 0:
        return None
    return {'width': width, 'height': height, 'fps': fps, 'backend': _backend(cv2)}


def scan_cameras(configured: dict | None = None) -> list[dict]:
    """枚举可用相机；``configured`` 为 camera.devices，用于标记已绑定设备。"""
    cv2 = _cv2()
    configured = configured or {}
    cameras: list[dict] = []
    seen: set[str] = set()
    for key, device, index in _candidates():
        identity = _identity(device)
        if identity in seen:
            continue
        info = _probe(cv2, device)
        if info is None:
            continue
        seen.add(identity)
        entry = {
            'id': key,
            'label': _label(device, index, info['width'], info['height'], info['fps']),
            'device': device,
            'width': info['width'],
            'height': info['height'],
            'fps': info['fps'],
            'backend': info['backend'],
            'configured': _bound(device, index, configured),
        }
        if index is not None:
            entry['index'] = index
        cameras.append(entry)
    return cameras


def _first_frame(capture):
    for _ in range(READ_ATTEMPTS):
        ok, image = capture.read()
        if ok and image is not None:
            return image
    return None


def test_camera(device, width: int | None = None, height: int | None = None, fps: float | None = None) -> dict:
    """打开一次设备，设置分辨率/帧率并抓一帧，返回 JPEG data URL。"""
    cv2 = _cv2()
    text = str(device).strip()
    if not text:
        raise RuntimeError('相机设备不能为空')
    if text.startswith('/') and not Path(text).exists():
        raise RuntimeError(f'相机设备不存在：{text}；请确认已插好 USB 或改用正确的 /dev/video* 节点')
    capture = _open(cv2, text)
    if capture is None:
        raise RuntimeError(
            f'无法打开相机 {text}：设备可能被占用（预览、采集任务或另一个终端），或当前用户没有访问权限'
        )
    try:
        if width:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
        if height:
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
        if fps:
            capture.set(cv2.CAP_PROP_FPS, float(fps))
        image = _first_frame(capture)
        if image is None:
            raise RuntimeError(
                f'相机 {text} 已打开但读取帧失败：设备被占用，或驱动不支持当前分辨率/帧率组合'
            )
        ok, buffer = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            raise RuntimeError(f'相机 {text} 抓帧成功但 JPEG 编码失败')
        actual_height, actual_width = image.shape[:2]
        actual_fps = round(float(capture.get(cv2.CAP_PROP_FPS) or 0), 2)
    finally:
        capture.release()
    if not actual_fps and fps:
        actual_fps = round(float(fps), 2)
    return {
        'ok': True,
        'image': 'data:image/jpeg;base64,' + base64.b64encode(buffer.tobytes()).decode('ascii'),
        'width': int(actual_width),
        'height': int(actual_height),
        'fps': actual_fps,
        'message': '',
    }
