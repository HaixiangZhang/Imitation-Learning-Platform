from threading import Lock

from fastapi import HTTPException, Request

from .services import teleop_service
from .services.job_service import JobService
from ..stream.service import StreamService


# Serialize device acquisition across the Web control entry points.
hardware_lock = Lock()


def require_idle_hardware(jobs: JobService) -> None:
    if teleop_service.get_session().active or any(
        job['action'] in ('record', 'remote') for job in jobs.list(status='running')
    ):
        raise HTTPException(409, '请先停止遥操作、采集或远程推理')


def get_jobs(request: Request) -> JobService:
    return request.app.state.jobs


def get_stream(request: Request) -> StreamService:
    service = getattr(request.app.state, 'stream', None)
    if service is None:
        service = StreamService.from_project_config()
        request.app.state.stream = service
    return service
