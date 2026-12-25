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
