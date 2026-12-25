"""独立的单模型推理服务。只在启动时加载受信任的本地 checkpoint。"""
import base64
import hmac
import io
import json
import logging
import math
import os
import threading

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from PIL import Image

from .config import load
from .hardware.dm_arm.params import ACTION_DIM
from .hub import disable
from .models import require
from .policies.observations import camera_aliases, policy_inputs
from .policies.registry import load_plugin

logger = logging.getLogger(__name__)


def _decode(payload, limits):
    obs = payload.get('observations') if isinstance(payload, dict) else None
    if not isinstance(obs, dict):
        raise ValueError('缺少 observations')
    state, images = obs.get('state'), obs.get('images')
    if (not isinstance(state, list) or len(state) != ACTION_DIM or
            not all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= float(np.finfo(np.float32).max)
                    for x in state)):
        raise ValueError('state 必须是七维有限数值')
    if not isinstance(images, dict) or len(images) > limits.max_cameras:
        raise ValueError('images 必须是相机键到 JPEG 的映射')
    frames = {}
    for key, value in images.items():
        if not key.startswith('observation.images.') or not isinstance(value, str):
            raise ValueError('相机键或图像格式不正确')
        with Image.open(io.BytesIO(base64.b64decode(value, validate=True)), formats=['JPEG']) as image:
            if image.width * image.height > limits.max_image_pixels:
                raise ValueError('图像尺寸超限')
            frames[key] = np.asarray(image.convert('RGB'))
    return {'state': state, 'images': frames}


def create_app(config, token: str) -> FastAPI:
    if not token or not token.isascii() or any(char.isspace() for char in token):
        raise ValueError('请设置非空的 ASCII 环境变量 ILBENCH_REMOTE_TOKEN，不含空白')
    if not config.inference.checkpoint:
        raise ValueError('请指定 inference.checkpoint')
    disable(config)
    require(config, 'infer')
    predictor = load_plugin(config).runtime(config)
    limits = config.remote.server
    lock = threading.Lock()
    current_session, next_step = None, 0
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def authenticate(request: Request, call_next):
        supplied = request.headers.get('authorization', '').encode()
        if not hmac.compare_digest(supplied, ('Bearer ' + token).encode()):
            return JSONResponse({'error': 'Unauthorized'}, status_code=401)
        return await call_next(request)

    @app.get('/health')
    def health():
        return {'ok': True, 'policy': config.policy.name, 'device': config.inference.device,
                'camera_keys': list(getattr(predictor, 'camera_keys', ()))}

    def predict_one(payload, session, step):
        nonlocal current_session, next_step
        try:
            obs = _decode(payload, limits)
            aliases = camera_aliases(obs['images'], predictor)
            inputs = policy_inputs(obs, config, aliases)
        except (ValueError, OSError, OverflowError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, '请检查七维关节状态、相机键、JPEG 编码及图像大小') from exc
        chunk_size = payload.get('chunk_size')
        if 'chunk_size' in payload and (type(chunk_size) is not int or not 2 <= chunk_size <= 50):
            raise HTTPException(422, 'chunk_size 必须为 2 到 50 的整数')
        with lock:
            if step and (session != current_session or step != next_step):
                raise HTTPException(409, '推理会话已更换或帧序号错误，请重新启动作业')
            try:
                if (not step or chunk_size) and hasattr(predictor, 'reset'):
                    predictor.reset()
                if chunk_size:
                    predict_chunk = getattr(predictor, 'predict_chunk', None)
                    if not callable(predict_chunk):
                        raise NotImplementedError
                    actions = np.asarray(predict_chunk(inputs, chunk_size))
                    if (actions.ndim != 2 or actions.shape[1] != ACTION_DIM or
                            not 2 <= actions.shape[0] <= chunk_size or actions.dtype.kind not in 'fiu'
                            or not np.isfinite(actions).all()):
                        raise ValueError('模型未返回有效的七维动作序列')
                    current_session, next_step = session, step + 1
                    return {'actions': actions.astype(float).tolist(), 'step': step}
                action = np.asarray(predictor(inputs), dtype=float)
                if action.shape != (ACTION_DIM,) or not np.isfinite(action).all():
                    raise ValueError('模型输出并非七维有限动作')
                current_session, next_step = session, step + 1
                return {'action': action.tolist()}
            except NotImplementedError as exc:
                current_session, next_step = None, 0
                raise HTTPException(501, '当前策略不支持该预测模式，请检查模型或改用单步推理') from exc
            except Exception as exc:
                current_session, next_step = None, 0
                logger.exception('模型预测失败')
                raise HTTPException(500, '模型预测失败，请检查服务端日志') from exc

    @app.post('/predict')
    async def predict(request: Request):
        session = request.headers.get('x-ilbench-session')
        step = request.headers.get('x-ilbench-step', '0')
        if not step.isascii() or not step.isdigit() or len(step) > 10 or (int(step) and not session):
            raise HTTPException(400, '无效的会话或帧序号')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > limits.max_request_bytes:
                raise HTTPException(413, '观测数据超限')
            body.extend(chunk)
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(400, '无效 JSON') from exc
        return await run_in_threadpool(predict_one, payload, session, int(step))

    return app


def main(argv=None):
    config = load(argv)
    server = config.remote.server
    app = create_app(config, os.environ.pop('ILBENCH_REMOTE_TOKEN', ''))
    uvicorn.run(app, host=server.host, port=server.port, workers=1, access_log=False)


if __name__ == '__main__':
    main()
