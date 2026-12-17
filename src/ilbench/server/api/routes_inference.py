"""远端推理：探测健康状态与转发观测。

请求体里缺省的 url/token/timeout_s 回落到 ``configs/remote/default.yaml``，
因此页面和 CLI 共用同一套参数。
"""

from fastapi import APIRouter

from ...config import load
from ...policies.remote_client import RemoteClient
from .schemas import RemoteSettingsRequest
from .schemas_inference import RemotePredictRequest

router = APIRouter(tags=['inference'])


def _client(body: RemoteSettingsRequest) -> RemoteClient:
    remote = dict(load([]).get('remote') or {})
    url = body.url if body.url is not None else remote.get('url')
    if not str(url or '').strip():
        raise ValueError(
            'remote.url 未配置：请在请求体传入 url 或设置 configs/remote/default.yaml'
        )
    token = body.token if body.token is not None else remote.get('token')
    timeout = body.timeout_s if body.timeout_s is not None else remote.get('timeout_s')
    return RemoteClient(url, str(token or ''), float(timeout or 10.0))


@router.post('/inference/remote/ping')
def ping(body: RemoteSettingsRequest | None = None):
    return _client(body or RemoteSettingsRequest()).ping()


@router.post('/inference/remote/predict')
def predict(body: RemotePredictRequest):
    return _client(body).predict(body.observations)
