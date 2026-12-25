import io
import json
import urllib.error

from ilbench.policies.remote_client import RemoteClient

URL = 'http://10.0.0.5:8000/predict'


class FakeResponse:
    def __init__(self, body: bytes = b'{}', status: int = 200):
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener(body: bytes = b'{"action": [0.1, 0.2]}', status: int = 200, error=None):
    calls = []

    def _open(request, timeout=None):
        calls.append((request, timeout))
        if error is not None:
            raise error
        return FakeResponse(body, status)

    _open.calls = calls
    return _open


def test_predict_success_posts_observations():
    fake = opener()
    client = RemoteClient(URL, token='secret', timeout_s=2.5, opener=fake)

    result = client.predict({'state': [0.0, 1.0]})

    assert result['ok'] is True
    assert result['action'] == [0.1, 0.2]
    assert result['raw'] == {'action': [0.1, 0.2]}
    assert result['message'] == 'ok'
    assert isinstance(result['latency_ms'], float)
    request, timeout = fake.calls[0]
    assert request.full_url == URL
    assert request.get_method() == 'POST'
    assert request.get_header('Authorization') == 'Bearer secret'
    assert json.loads(request.data) == {'observations': {'state': [0.0, 1.0]}}
    assert timeout == 2.5


def test_ping_rewrites_predict_suffix_to_health():
    fake = opener(body=b'')
    client = RemoteClient(URL, opener=fake)

    result = client.ping()

    assert result['ok'] is True
    assert result['status'] == 200
    assert fake.calls[0][0].full_url == 'http://10.0.0.5:8000/health'


def test_ping_appends_health_to_base_url():
    fake = opener(body=b'')
    client = RemoteClient('http://10.0.0.5:8000/', opener=fake)

    client.ping()

    assert fake.calls[0][0].full_url == 'http://10.0.0.5:8000/health'


def test_predict_reports_timeout_without_raising():
    fake = opener(error=TimeoutError('timed out'))
    client = RemoteClient(URL, timeout_s=1.0, opener=fake)

    result = client.predict({'state': []})

    assert result['ok'] is False
    assert result['action'] is None
    assert '请求超时（1000 ms）' in result['message']


def test_predict_reports_connection_error_without_raising():
    fake = opener(error=urllib.error.URLError('connection refused'))
    client = RemoteClient(URL, opener=fake)

    result = client.predict({'state': []})

    assert result['ok'] is False
    assert 'connection refused' in result['message']


def test_predict_reports_non_2xx_status():
    error = urllib.error.HTTPError(URL, 502, 'Bad Gateway', {}, io.BytesIO(b'upstream down'))
    client = RemoteClient(URL, opener=opener(error=error))

    result = client.predict({'state': []})

    assert result['ok'] is False
    assert 'HTTP 502' in result['message']
    assert 'upstream down' in result['message']


def test_predict_rejects_invalid_json():
    client = RemoteClient(URL, opener=opener(body=b'not json'))

    result = client.predict({'state': []})

    assert result['ok'] is False
    assert 'JSON' in result['message']
    assert result['raw'] is None


def test_predict_rejects_missing_action():
    client = RemoteClient(URL, opener=opener(body=b'{"error": "no action"}'))

    result = client.predict({'state': []})

    assert result['ok'] is False
    assert result['action'] is None
    assert 'action' in result['message']
    assert result['raw'] == {'error': 'no action'}


def test_missing_url_is_reported_not_raised():
    client = RemoteClient(None)

    assert client.ping()['ok'] is False
    assert 'remote.url' in client.ping()['message']
    assert client.predict({'state': []})['ok'] is False


def test_authenticated_remote_does_not_echo_token():
    secret = 'fixture-private'
    fake = opener(body=json.dumps({'action': [1.0], 'debug': secret}).encode())
    result = RemoteClient(URL, token=secret, opener=fake).predict({})
    assert secret not in json.dumps(result)
    assert result['action'] == [1.0]
    assert 'Authorization' not in fake.calls[0][0].headers
    error = urllib.error.HTTPError(URL, 401, secret, {}, io.BytesIO(secret.encode()))
    assert secret not in str(RemoteClient(URL, token=secret, opener=opener(error=error)).ping())


def test_tunnel_keeps_connection_and_never_replays_on_disconnect():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    calls = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_GET(self):
            self.rfile.read(int(self.headers.get('Content-Length', 0)))
            calls.append((self.client_address, self.path, self.headers.get('Authorization'),
                          self.headers.get('X-Ilbench-Session'), self.headers.get('X-Ilbench-Step')))
            if len(calls) == 4:
                self.close_connection = True
                return
            body = b'{"action":[0.1]}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = RemoteClient(f'http://127.0.0.1:{server.server_port}/predict', 'test-only', 2)
            with client.rollout_connection():
                assert client.ping()['ok']
                assert client.predict({})['ok']
                assert client.predict({})['ok']
                assert not client.predict({})['ok']
            assert len({item[0] for item in calls}) == 1
            assert [item[1] for item in calls] == ['/health', '/predict', '/predict', '/predict']
            assert all(item[2] == 'Bearer test-only' for item in calls)
            assert calls[1][3] and len({item[3] for item in calls[1:]}) == 1
            assert [item[4] for item in calls] == [None, '0', '1', '2']
            assert client._connection is None
        finally:
            server.shutdown()
            thread.join()


def test_predict_chunk_checks_step_length_and_values_without_retry():
    rows = [[0.1] * 7, [0.2] * 7]
    fake = opener(body=json.dumps({'step': 0, 'actions': rows}).encode())
    client = RemoteClient(URL, token='test', opener=fake)
    for bad in (None, False, 1, 2.5, 51):
        assert not client.predict_chunk({}, bad)['ok']
    assert not fake.calls
    assert client.predict_chunk({}, 3)['actions'] == rows
    request, _ = fake.calls[0]
    assert json.loads(request.data) == {'observations': {}, 'chunk_size': 3}
    assert request.get_header('X-ilbench-step') == '0'
    assert request.get_header('Authorization') == 'Bearer test'
    assert not client.predict_chunk({}, 3)['ok']  # 重放步号 0
    assert len(fake.calls) == 2

    for bad in ([rows[0]], rows * 2, [[1] * 6] * 2, [[True] * 7] * 2, [[float('nan')] * 7] * 2):
        invalid = opener(body=json.dumps({'step': 0, 'actions': bad}).encode())
        assert RemoteClient(URL, opener=invalid).predict_chunk({}, 2)['actions'] is None
    assert '更新' in RemoteClient(URL, opener=opener()).predict_chunk({}, 2)['message']
