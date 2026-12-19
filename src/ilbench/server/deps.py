from threading import Lock

from fastapi import HTTPException, Request

from .services import teleop_service
from .services.job_service import JobService
from ..stream.service import StreamService


# Serialize device acquisition across the Web control entry points.
hardware_lock = Lock()
# 删除数据集和启动作业不能交错，停止/失能无需此锁。
dataset_lock = Lock()
_stream_lock = Lock()


def uses_hardware(job: dict) -> bool:
    return job['action'] in ('record', 'remote') or job.get('local_mode') in ('preview', 'execute')


def require_idle_hardware(jobs: JobService) -> None:
    if teleop_service.get_session().active or any(
        uses_hardware(job) for job in jobs.list(status='running')
    ):
        raise HTTPException(409, '请先停止遥操作、采集或设备推理')


def get_jobs(request: Request) -> JobService:
    return request.app.state.jobs


def get_stream(request: Request) -> StreamService:
    with _stream_lock:
        service = getattr(request.app.state, 'stream', None)
        if service is None:
            service = StreamService.from_project_config()
            request.app.state.stream = service
        return service
