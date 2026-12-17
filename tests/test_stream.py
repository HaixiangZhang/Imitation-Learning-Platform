import pytest

pytest.importorskip('fastapi')

from fastapi.testclient import TestClient

from conftest import camera_name
from ilbench.config import load
from ilbench.server.app import create_app
from ilbench.stream.service import StreamService

JPEG = b'\xff\xd8\xff\xd9'
CAMERA = camera_name()


def test_info_lists_cameras():
    info = StreamService(load([])).info()
    assert info['enabled'] is True
    assert info['mode'] == 'local'
    assert info['transport'] == 'mjpeg'
    assert [camera['name'] for camera in info['cameras']] == [CAMERA]
    assert info['remote']['enabled'] is False


def test_push_ingest_and_snapshot():
    service = StreamService(load([]))
    assert service.snapshot(CAMERA) is None
    assert service.ingest(CAMERA, JPEG)['ok'] is True
    assert service.snapshot(CAMERA) == JPEG


def test_ingest_rejects_non_jpeg_and_unknown_camera():
    service = StreamService(load([]))
    with pytest.raises(ValueError, match='JPEG'):
        service.ingest(CAMERA, b'not-a-frame')
    with pytest.raises(ValueError, match='unknown camera'):
        service.ingest('other', JPEG)


def test_ingest_token():
    service = StreamService(load(['stream.ingest_token=secret']))
    with pytest.raises(ValueError, match='invalid stream token'):
        service.ingest(CAMERA, JPEG, 'wrong')
    assert service.ingest(CAMERA, JPEG, 'secret')['ok'] is True


def test_invalid_mode_rejected():
    with pytest.raises(ValueError, match='stream.mode'):
        StreamService(load(['stream.mode=webrtc']))


def test_reload_cameras_drops_unbound_camera(monkeypatch):
    from ilbench.stream import service as stream_service

    service = StreamService(load([]))
    monkeypatch.setattr(stream_service, 'camera_devices', lambda config: {})
    service.reload_cameras()
    assert service.info()['cameras'] == []
    with pytest.raises(ValueError, match='unknown camera'):
        service.ingest('ghost', JPEG)


def test_reload_cameras_keeps_list_when_config_invalid(monkeypatch):
    from ilbench.stream import service as stream_service

    service = StreamService(load([]))
    before = [camera['name'] for camera in service.info()['cameras']]

    def broken(config):
        raise ValueError('camera.devices names must match camera.keys')

    monkeypatch.setattr(stream_service, 'camera_devices', broken)
    service.reload_cameras()
    assert [camera['name'] for camera in service.info()['cameras']] == before


def test_stream_api_round_trip():
    client = TestClient(create_app(), base_url='http://127.0.0.1')
    info = client.get('/api/stream')
    assert info.status_code == 200
    assert info.json()['cameras'][0]['name'] == CAMERA

    pushed = client.post(f'/api/stream/{CAMERA}/frames', content=JPEG)
    assert pushed.status_code == 200
    snapshot = client.get(f'/api/stream/{CAMERA}/snapshot')
    assert snapshot.status_code == 200
    assert snapshot.headers['content-type'] == 'image/jpeg'
    assert snapshot.content == JPEG

    assert client.post('/api/stream/other/frames', content=JPEG).status_code == 400
