import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ilbench.server.api import routes_terminal
from ilbench.server.app import create_app


@pytest.fixture(autouse=True)
def _clear_studio_env(monkeypatch):
    monkeypatch.delenv('STUDIO_TOKEN', raising=False)
    monkeypatch.delenv('STUDIO_PORT', raising=False)
    monkeypatch.delenv('STUDIO_CORS_ORIGINS', raising=False)


def test_origin_matches_host_port():
    assert routes_terminal._allowed_origin('http://127.0.0.1:8765', '127.0.0.1:8765')
    assert routes_terminal._allowed_origin('http://localhost:8765', '127.0.0.1:8765')
    assert routes_terminal._allowed_origin('http://[::1]:8765', '[::1]:8765')


def test_origin_rejects_other_local_port():
    assert not routes_terminal._allowed_origin('http://127.0.0.1:9999', '127.0.0.1:8765')
    assert not routes_terminal._allowed_origin('http://localhost:3000', '127.0.0.1:8765')


def test_origin_rejects_non_loopback_and_non_http():
    assert not routes_terminal._allowed_origin('https://example.com', '127.0.0.1:8765')
    assert not routes_terminal._allowed_origin('http://evil.example:8765', '127.0.0.1:8765')
    assert not routes_terminal._allowed_origin('file:///tmp/page.html', '127.0.0.1:8765')
    assert not routes_terminal._allowed_origin('null', '127.0.0.1:8765')


def test_missing_origin_allowed_for_non_browser_clients():
    assert routes_terminal._allowed_origin('', '127.0.0.1:8765')


def test_origin_ports_follow_env(monkeypatch):
    monkeypatch.setenv('STUDIO_PORT', '9000')
    monkeypatch.setenv('STUDIO_CORS_ORIGINS', 'http://localhost:9000')
    assert routes_terminal._allowed_origin('http://localhost:9000', 'testserver')
    assert not routes_terminal._allowed_origin('http://localhost:5173', 'testserver')


def test_vite_dev_origin_allowed_by_default():
    # Vite 代理设置 changeOrigin，Host 变成 8765，但浏览器页面的 Origin 仍是 5173。
    assert routes_terminal._allowed_origin('http://localhost:5173', '127.0.0.1:8765')


def test_studio_token_authorizes_foreign_origin(monkeypatch):
    monkeypatch.setenv('STUDIO_TOKEN', 'secret')
    assert routes_terminal._authorized('https://tunnel.example.com', '127.0.0.1:8765', 'secret')
    assert not routes_terminal._authorized('https://tunnel.example.com', '127.0.0.1:8765', 'wrong')
    assert not routes_terminal._authorized('https://tunnel.example.com', '127.0.0.1:8765', None)
    assert routes_terminal._authorized('http://127.0.0.1:8765', '127.0.0.1:8765', None)


def test_token_env_empty_is_not_auth(monkeypatch):
    monkeypatch.delenv('STUDIO_TOKEN', raising=False)
    assert not routes_terminal._token_matches('')
    assert not routes_terminal._token_matches('secret')
    assert not routes_terminal._authorized('https://tunnel.example.com', '127.0.0.1:8765', 'secret')


def test_websocket_rejects_other_local_port():
    client = TestClient(create_app())
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(
            '/api/terminal/ws',
            headers={'origin': 'http://localhost:9999', 'host': '127.0.0.1:8765'},
        ):
            pass
    assert excinfo.value.code == 1008


def test_websocket_rejects_wrong_studio_token(monkeypatch):
    monkeypatch.setenv('STUDIO_TOKEN', 'secret')
    client = TestClient(create_app())
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(
            '/api/terminal/ws?token=wrong',
            headers={'origin': 'https://tunnel.example.com', 'host': '127.0.0.1:8765'},
        ):
            pass
    assert excinfo.value.code == 1008
