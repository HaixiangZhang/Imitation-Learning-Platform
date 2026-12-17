import pytest
from fastapi.testclient import TestClient

from conftest import camera_name
from ilbench.config import load
from ilbench.server.app import create_app
from ilbench.stream.service import StreamService

JPEG = b'\xff\xd8\xff\xd9'
CAMERA = camera_name()


def test_ingest_without_token_accepts_local_origin():
    service = StreamService(load([]))
    result = service.ingest(CAMERA, JPEG, origin='http://127.0.0.1:8765')
    assert result['ok'] is True


def test_ingest_without_token_accepts_missing_origin():
    service = StreamService(load([]))
    assert service.ingest(CAMERA, JPEG)['ok'] is True


def test_ingest_without_token_rejects_foreign_origin():
    service = StreamService(load([]))
    with pytest.raises(ValueError, match='ingest_token'):
        service.ingest(CAMERA, JPEG, origin='https://evil.example')
    with pytest.raises(ValueError, match='ingest_token'):
        service.ingest(CAMERA, JPEG, origin='null')
    assert service.snapshot(CAMERA) is None


def test_ingest_token_allows_remote_origin():
    service = StreamService(load(['stream.ingest_token=secret']))
    assert service.ingest(CAMERA, JPEG, 'secret', origin='https://camera.example.net')['ok'] is True
    with pytest.raises(ValueError, match='invalid stream token'):
        service.ingest(CAMERA, JPEG, 'wrong', origin='https://camera.example.net')


def test_info_warns_when_token_empty():
    info = StreamService(load([])).info()
    assert info['ingest']['token_required'] is False
    assert 'ingest_token' in info['ingest']['warning']


def test_info_has_no_warning_with_token():
    info = StreamService(load(['stream.ingest_token=secret'])).info()
    assert info['ingest']['token_required'] is True
    assert info['ingest']['warning'] == ''


def test_api_ingest_enforces_origin():
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    rejected = client.post(
        f'/api/stream/{CAMERA}/frames',
        content=JPEG,
        headers={'origin': 'https://evil.example'},
    )
    assert rejected.status_code == 400
    assert 'ingest_token' in rejected.json()['error']

    accepted = client.post(
        f'/api/stream/{CAMERA}/frames',
        content=JPEG,
        headers={'origin': 'http://127.0.0.1:8765'},
    )
    assert accepted.status_code == 200
    assert accepted.json()['ok'] is True
