"""远端策略服务客户端。

把本机观测 POST 给 HTTP 服务并取回动作；网络错误、非 2xx、非法 JSON 都转成
``ok: false`` + 可读 message，调用方无需捕获裸异常。
"""

from __future__ import annotations

import http.client
import json
import math
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit

from ..config.snapshot import redact
from ..hardware.dm_arm.params import ACTION_DIM


class RemoteClient:
    def __init__(self, url, token: str = '', timeout_s: float = 10.0, opener=None):
        self.url = str(url or '').strip().rstrip('/')
        self.token = str(token or '')
        self.timeout_s = float(timeout_s)
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError('远程超时必须为有限正数')
        if self.url:
            parsed = urlsplit(self.url)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None:
                raise ValueError('请使用 HTTP(S) 推理地址，凭据请单独填写')
        self._session = uuid.uuid4().hex
        self._step = 0
        self._opener = opener or urllib.request.urlopen
        self._connection = None

    @contextmanager
    def rollout_connection(self):
        """SSH 隧道内一个任务复用一个连接，不跨任务共享令牌或重试预测。"""
        target = urlsplit(self.url)
        if (target.scheme != 'http' or target.hostname not in ('127.0.0.1', '::1', 'localhost')
                or self._opener is not urllib.request.urlopen):
            yield
            return
        connection = http.client.HTTPConnection(target.hostname, target.port, timeout=self.timeout_s)
        self._connection = connection
        try:
            yield
        finally:
            self._connection = None
            connection.close()

    def _tunnel_request(self, request):
        connection = self._connection
        try:
            connection.request(request.get_method(), request.selector, request.data, dict(request.header_items()))
            with connection.getresponse() as response:
                content = response.read()
                status = response.status
        except Exception:
            connection.close()
            raise
        # SSH 本地端口只指向固定服务。禁止转发重定向或回显错误正文。
        return {'status': status, 'body': content, 'message': f'HTTP {status}'}

    def health_url(self) -> str:
        """``.../predict`` 换成 ``.../health``，其余地址追加 ``/health``。"""
        self._require_url()
        if self.url.endswith('/predict'):
            return self.url[: -len('/predict')] + '/health'
        return self.url + '/health'

    def ping(self):
        started = time.perf_counter()
        try:
            response = self._send(self.health_url(), 'GET')
        except ValueError as exc:
            return {'ok': False, 'status': 0, 'latency_ms': 0.0, 'message': str(exc)}
        latency = _latency_ms(started)
        if not 200 <= response['status'] < 300:
            return {'ok': False, 'status': response['status'], 'latency_ms': latency,
                    'message': response['message']}
        return {'ok': True, 'status': response['status'], 'latency_ms': latency, 'message': 'ok'}

    def predict(self, observations: dict):
        started = time.perf_counter()
        if not isinstance(observations, dict):
            return _failed_predict(0.0, 'observations 必须是映射（dict）')
        try:
            body = json.dumps({'observations': observations}).encode('utf-8')
            response = self._send(self.url, 'POST', body)
        except (ValueError, TypeError) as exc:
            return _failed_predict(_latency_ms(started), f'观测无法序列化为 JSON：{exc}')
        latency = _latency_ms(started)
        if not 200 <= response['status'] < 300:
            return _failed_predict(latency, response['message'])
        try:
            data = json.loads(response['body'] or b'null')
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _failed_predict(latency, f'响应不是合法 JSON：{exc}')
        data = redact(data)
        action = data.get('action') if isinstance(data, dict) else None
        if not _is_number_list(action):
            return {'ok': False, 'action': None, 'latency_ms': latency,
                    'message': '响应缺少数字数组 action', 'raw': None if self.token else data}
        return {'ok': True, 'action': [float(value) for value in action], 'latency_ms': latency,
                'message': 'ok', 'raw': {'action': action} if self.token else data}

    def predict_chunk(self, observations: dict, chunk_size: int) -> dict:
        """请求一次独立规划，拒绝旧服务返回的单动作和乱序结果。"""
        started = time.perf_counter()

        def failed(message):
            return {'ok': False, 'actions': None, 'latency_ms': _latency_ms(started), 'message': message}

        if type(chunk_size) is not int or not 2 <= chunk_size <= 50:
            return failed('chunk_size 必须为 2 到 50 的整数')
        if not isinstance(observations, dict):
            return failed('observations 必须是映射（dict）')
        step = self._step
        try:
            body = json.dumps({'observations': observations, 'chunk_size': chunk_size}, allow_nan=False)
            response = self._send(self.url, 'POST', body.encode())
            if response['status'] == 501:
                return failed('HTTP 501 当前策略不支持原生动作序列，请改用单步推理')
            if not 200 <= response['status'] < 300:
                return failed(response['message'])
            data = json.loads(response['body'])
            if not isinstance(data, dict) or 'actions' not in data:
                return failed('未收到动作序列，请更新 GPU 端服务并检查模型支持')
            if type(data.get('step')) is not int or data['step'] != step:
                return failed('远端动作序列帧序号不匹配')
            actions = data['actions']
            if (not isinstance(actions, list) or not 2 <= len(actions) <= chunk_size
                    or not all(_is_number_list(row) and len(row) == ACTION_DIM for row in actions)):
                return failed('远端动作序列必须为多步七维有限数值')
            return {'ok': True, 'actions': [list(map(float, row)) for row in actions],
                    'latency_ms': _latency_ms(started), 'message': 'ok'}
        except (ValueError, TypeError, OverflowError, RecursionError):
            return failed('无法编码观测或解析远端动作序列')

    def _require_url(self) -> None:
        if not self.url:
            raise ValueError('remote.url 未配置：请在 configs/remote/default.yaml 或请求体里填入远端服务地址')

    def _send(self, url: str, method: str, body: bytes | None = None) -> dict:
        self._require_url()
        headers = {'Accept': 'application/json'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
            headers['X-Ilbench-Session'] = self._session
            headers['X-Ilbench-Step'] = str(self._step)
            self._step += 1
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        # Never forward a bearer token to a redirect target.
        if self.token:
            request.remove_header('Authorization')
            request.add_unredirected_header('Authorization', 'Bearer ' + self.token)
        try:
            if self._connection is not None:
                return self._tunnel_request(request)
            with self._opener(request, timeout=self.timeout_s) as response:
                content = response.read()
                return {'status': int(getattr(response, 'status', 200)), 'body': content,
                        'message': 'ok'}
        except urllib.error.HTTPError as exc:
            if self.token:
                return {'status': int(exc.code), 'body': b'', 'message': f'HTTP {exc.code}'}
            detail = _error_detail(exc)
            return {'status': int(exc.code), 'body': b'',
                    'message': f'HTTP {exc.code} {exc.reason}{detail}'}
        except (TimeoutError, urllib.error.URLError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(exc.reason, TimeoutError):
                return {'status': 0, 'body': b'', 'message': f'请求超时（{self.timeout_s * 1000:g} ms）'}
            if self.token:
                return {'status': 0, 'body': b'', 'message': '远端连接失败'}
            return {'status': 0, 'body': b'', 'message': f'连接失败：{exc.reason}'}
        except Exception as exc:
            if self.token:
                return {'status': 0, 'body': b'', 'message': f'请求失败：{type(exc).__name__}'}
            return {'status': 0, 'body': b'', 'message': f'请求失败：{type(exc).__name__}: {exc}'}


def _failed_predict(latency: float, message: str) -> dict:
    return {'ok': False, 'action': None, 'latency_ms': latency, 'message': message, 'raw': None}


def _latency_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _is_number_list(value) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item) for item in value)
    )


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """尽量带上服务端返回的错误正文，便于排查。"""
    try:
        text = exc.read().decode('utf-8', 'replace').strip()
    except Exception:
        return ''
    return f': {text[:200]}' if text else ''
