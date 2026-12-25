import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import PROJECT_NAME, __version__
from ..paths import PROJECT_ROOT
from .api import (
    routes_cameras,
    routes_config,
    routes_data,
    routes_docs,
    routes_hardware,
    routes_inference,
    routes_jobs,
    routes_layout,
    routes_models,
    routes_runtime,
    routes_stream,
    routes_teleop,
    routes_terminal,
)
from .services import teleop_service
from .services.connection_service import Connection
from .services.job_service import JobService

logger = logging.getLogger('ilbench.server')

TRUSTED_HOSTS = ['127.0.0.1', 'localhost']


def _static_dir() -> Path | None:
    env = os.environ.get('STUDIO_STATIC_DIR')
    candidates = [Path(env)] if env else [PROJECT_ROOT / 'web' / 'dist']
    for path in candidates:
        if path.is_dir():
            return path
    return None


def _trusted_hosts() -> list[str]:
    extra = [item.strip() for item in os.environ.get('STUDIO_ALLOWED_HOSTS', '').split(',') if item.strip()]
    return TRUSTED_HOSTS + extra


def _field_errors(exc: RequestValidationError) -> list[dict]:
    return [
        {
            'loc': [str(part) for part in error.get('loc', ())],
            'msg': str(error.get('msg', '')),
            'type': str(error.get('type', '')),
        }
        for error in exc.errors()
    ]


async def _shutdown(app: FastAPI) -> None:
    try:
        await asyncio.to_thread(teleop_service.get_session().stop)
    except Exception:
        logger.exception('failed to stop teleop session')
    jobs = getattr(app.state, 'jobs', None)
    if jobs is not None:
        try:
            await asyncio.to_thread(jobs.runner.shutdown)
        except Exception:
            logger.exception('failed to stop job runner')
    try:
        await asyncio.to_thread(app.state.connection.pairing.cancel)
        await asyncio.to_thread(app.state.connection.stop)
    except Exception:
        logger.exception('failed to stop remote inference connection')
    stream = getattr(app.state, 'stream', None)
    if stream is not None:
        try:
            await asyncio.to_thread(stream.close)
        except Exception:
            logger.exception('failed to stop stream service')
        finally:
            app.state.stream = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await _shutdown(app)


def create_app(job_service: JobService | None = None) -> FastAPI:
    app = FastAPI(title=PROJECT_NAME, version=__version__, lifespan=lifespan)
    app.state.jobs = job_service or JobService()
    app.state.connection = Connection()

    origins = [
        item.strip()
        for item in os.environ.get(
            'STUDIO_CORS_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173'
        ).split(',')
        if item.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=['*'],
        allow_headers=['*'],
    )
    # 只接受本机 Host，挡住 DNS rebinding 和外部页面对本地服务的访问。
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_trusted_hosts())

    app.include_router(routes_config.router, prefix='/api')
    app.include_router(routes_data.router, prefix='/api')
    app.include_router(routes_jobs.router, prefix='/api')
    app.include_router(routes_layout.router, prefix="/api")
    app.include_router(routes_runtime.router, prefix='/api')
    app.include_router(routes_stream.router, prefix='/api')
    app.include_router(routes_terminal.router, prefix='/api')
    app.include_router(routes_cameras.router, prefix='/api')
    app.include_router(routes_hardware.router, prefix='/api')
    app.include_router(routes_models.router, prefix='/api')
    app.include_router(routes_inference.router, prefix='/api')
    app.include_router(routes_docs.router, prefix='/api')
    app.include_router(routes_teleop.router, prefix='/api')

    @app.get('/api/health')
    def health():
        return {'ok': True}

    @app.get('/api/version')
    def version():
        """后端版本，前端据此判断静态资源是否落后于服务端。"""
        return {'version': __version__}

    @app.exception_handler(ValueError)
    async def invalid_request(request: Request, exc: ValueError):
        return JSONResponse({'error': str(exc)}, status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse({'error': str(exc.detail)}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse({'error': 'Invalid request', 'errors': _field_errors(exc)}, status_code=422)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        request_id = uuid.uuid4().hex[:12]
        logger.error(
            'unhandled server error request_id=%s method=%s path=%s',
            request_id,
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse({'error': 'Internal server error', 'request_id': request_id}, status_code=500)

    static = _static_dir()
    if static is not None:
        root = static.resolve()

        @app.get('/{full_path:path}', include_in_schema=False)
        def serve_frontend(full_path: str):
            if full_path.startswith('api/'):
                raise HTTPException(404, 'not found')
            target = (root / full_path).resolve()
            index = root / 'index.html'
            if target.is_file() and target.is_relative_to(root) and target != index:
                return FileResponse(target)
            if full_path.startswith('assets/'):
                raise HTTPException(404, 'asset not found')
            if index.is_file():
                return FileResponse(index, headers={'Cache-Control': 'no-cache'})
            raise HTTPException(404, 'not found')

    return app


app = create_app()


def main():
    import uvicorn

    port = int(os.environ.get('STUDIO_PORT', '8765'))
    print(f'{PROJECT_NAME} http://127.0.0.1:{port}', flush=True)
    uvicorn.run(app, host='127.0.0.1', port=port)


if __name__ == '__main__':
    main()
