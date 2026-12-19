from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from ilbench.config import load
from ilbench.server.api import routes_cameras, routes_jobs, routes_stream
from ilbench.server.api.schemas import LaunchRequest
from ilbench.server.api.schemas_cameras import CameraTestRequest
from ilbench.stream.service import StreamService
from ilbench.stream.source import LocalCameraSource


@pytest.fixture
def preview(monkeypatch):
    stream = StreamService(load([]))
    camera = next(iter(stream.cameras))
    # 不运行真实线程。以可控的 is_alive 模拟阻塞在 VideoCapture.read 的驱动。
    def start(source):
        source._thread = Mock()
        source._thread.is_alive.return_value = False

    monkeypatch.setattr(LocalCameraSource, 'start', start)
    return stream, camera


def test_stale_disconnect_does_not_stop_restored_camera(preview):
    stream, camera = preview
    old = stream.add_viewer(camera)
    assert stream.add_viewer(camera) is old
    stream.bus.publish(camera, b'old frame')
    source = stream._sources[camera]
    stream.stop()
    assert not source.running
    assert stream.snapshot(camera) is None
    new = stream.add_viewer(camera)
    assert new is not old
    stream.remove_viewer(camera, old)
    assert stream.info()['cameras'][0]['viewers'] == 1
    stream.remove_viewer(camera, new)
    assert not stream._sources


def test_blocked_preview_never_hands_off_until_thread_exits(preview):
    stream, camera = preview
    lease = stream.add_viewer(camera)
    source = stream._sources[camera]
    source._thread.is_alive.return_value = True
    stream.remove_viewer(camera, lease)
    jobs = Mock()
    jobs.list.return_value = []
    request = LaunchRequest(action='record', confirm=True)
    with pytest.raises(ValueError, match='尚未释放设备'):
        routes_jobs.launch(request, jobs, stream)
    jobs.launch.assert_not_called()
    with pytest.raises(ValueError, match='尚未释放设备'):
        stream.add_viewer(camera)
    assert stream._sources[camera] is source
    source._thread.is_alive.return_value = False
    routes_jobs.launch(request, jobs, stream)
    jobs.launch.assert_called_once()
    assert not stream._sources


@pytest.mark.parametrize('action', ['record', 'remote'])
def test_running_job_blocks_preview_and_scan(preview, action):
    stream, camera = preview
    jobs = Mock()
    jobs.list.return_value = [{'status': 'running', 'action': action}]
    assert routes_stream.stream_info(stream, jobs)['occupied']
    with pytest.raises(HTTPException) as exc:
        routes_stream.mjpeg(camera, None, stream, jobs)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        routes_cameras.scan(jobs, stream)
    assert exc.value.status_code == 409
    assert not stream._sources


def test_scan_and_single_frame_test_wait_for_preview_release(preview, monkeypatch):
    stream, camera = preview
    jobs = SimpleNamespace(list=lambda **_: [])

    def probe(*args):
        assert not stream._sources
        return {'ok': True}

    monkeypatch.setattr(routes_cameras.camera_service, 'scan', probe)
    monkeypatch.setattr(routes_cameras.camera_service, 'test', probe)
    stream.add_viewer(camera)
    assert routes_cameras.scan(jobs, stream)['ok']
    stream.add_viewer(camera)
    assert routes_cameras.test(CameraTestRequest(device='fake'), jobs, stream)['ok']
