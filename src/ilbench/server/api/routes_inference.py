"""远端推理：探测健康状态与转发观测。

请求体里缺省的 url/token/timeout_s 回落到 ``configs/remote/default.yaml``，
因此页面和 CLI 共用同一套参数。
"""

import subprocess

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ...config import load
from ...policies.remote_client import RemoteClient
from ...runtime.rollout import read_observation
from ..services.ssh_pairing import interfaces, login_user
from ..deps import get_jobs, get_stream, hardware_lock, require_idle_hardware
from .schemas import RemoteSettingsRequest
from .routes_terminal import _allowed_origin
from .schemas_inference import (HostConnection, PairApprove, PairInvite, PairJoin, RemotePredictRequest,
                                ServerConnection, StopConnection)

router = APIRouter(tags=['inference'])


def _client(body: RemoteSettingsRequest) -> RemoteClient:
    remote = dict(load([]).get('remote') or {})
    url = body.url if body.url is not None else remote.get('url')
    if not str(url or '').strip():
        raise ValueError(
            'remote.url 未配置：请在请求体传入 url 或设置 configs/remote/default.yaml'
        )
    token = body.token
    if token is None and url == remote.get('url'):
        token = remote.get('token')
    timeout = body.timeout_s if body.timeout_s is not None else remote.get('timeout_s')
    return RemoteClient(url, str(token or ''), float(timeout or 10.0))


@router.post('/inference/remote/ping')
def ping(body: RemoteSettingsRequest | None = None):
    return _client(body or RemoteSettingsRequest()).ping()


@router.post('/inference/remote/predict')
def predict(body: RemotePredictRequest, jobs=Depends(get_jobs), stream=Depends(get_stream)):
    client = _client(body)
    if not body.capture:
        return client.predict(body.observations)
    if body.observations:
        raise ValueError('capture 与 observations 不能同时指定')
    try:
        with hardware_lock:
            require_idle_hardware(jobs)
            stream.stop()
            config = load([])
            if body.preview_low_bandwidth is not None:
                config.remote['preview_low_bandwidth'] = body.preview_low_bandwidth
            observation = read_observation(config)
    except (ImportError, RuntimeError, OSError) as exc:
        raise ValueError(f'只读采样失败，请检查设备与依赖：{exc}') from exc
    return client.predict(observation)


def _connection(request: Request):
    if (not request.client or request.client.host not in ('127.0.0.1', '::1')
            or not _allowed_origin(request.headers.get('origin', ''), request.headers.get('host', ''))):
        raise HTTPException(403, '仅允许本机页面管理推理连接')
    if request.method == 'POST' and request.headers.get('content-type', '').split(';')[0] != 'application/json':
        raise HTTPException(415, '仅接受 JSON 请求')
    return request.app.state.connection


@router.get('/inference/connection')
def connection_status(service=Depends(_connection)):
    return service.status()


@router.post('/inference/connection/start')
def start_connection(body: HostConnection | ServerConnection, service=Depends(_connection)):
    return service.start(body)


@router.post('/inference/connection/stop')
def stop_connection(body: StopConnection, service=Depends(_connection), jobs=Depends(get_jobs)):
    if body.role == 'host' and jobs.list(action='remote', status='running'):
        raise ValueError('请先停止远程推理作业，再断开隧道')
    return service.stop(body.role)


def _pairing(request: Request, service=Depends(_connection)):
    # Require a browser request from a trusted local Studio for changes to SSH trust.
    if not request.headers.get('origin'):
        raise HTTPException(403, '请从本机 Studio 页面操作配对')
    return service.pairing


@router.post('/inference/pairing/interfaces')
def pairing_interfaces(service=Depends(_pairing)):
    addresses, tailscale_ip = interfaces()
    return {'addresses': addresses, 'username': login_user(), 'tailscale_ip': tailscale_ip}


@router.post('/inference/pairing/invite')
def pairing_invite(body: PairInvite, response: Response, service=Depends(_pairing)):
    try:
        response.headers['Cache-Control'] = 'no-store'
        return service.invite(body.address, body.ssh_port, load([]).remote.server.port)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('无法生成临时配对证书，请检查 OpenSSL 和 SSH 主机公钥') from exc


@router.post('/inference/pairing/status')
def pairing_status(service=Depends(_pairing)):
    return service.status()


@router.post('/inference/pairing/cancel')
def pairing_cancel(service=Depends(_pairing)):
    return service.cancel()


@router.post('/inference/pairing/join')
def pairing_join(body: PairJoin, service=Depends(_pairing)):
    try:
        return service.join(body.code.get_secret_value(), load([]).remote.server.port)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('配对失败，请检查配对码、网卡、8767 端口、系统时间和 ssh-keygen') from exc


@router.post('/inference/pairing/approve')
def pairing_approve(body: PairApprove, service=Depends(_pairing)):
    try:
        return service.approve(body.fingerprint)
    except OSError as exc:
        raise ValueError('无法登记公钥，请检查当前账号的 SSH 文件权限') from exc
