from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictBool

from ..deps import get_jobs, hardware_lock, require_idle_hardware
from ..services import gpu_processes

from ..services.runtime_cache import snapshot

router = APIRouter(tags=['runtime'])


@router.get('/runtime')
def runtime():
    return snapshot()


@router.post('/runtime/scan')
def scan_runtime():
    return snapshot(scan=True)


@router.post('/runtime/bind')
def bind_runtime():
    return snapshot(bind=True)


class GpuConfirmation(BaseModel, extra='forbid'):
    ticket: str
    confirm: StrictBool


def _local(request: Request):
    if not request.client or request.client.host not in ('127.0.0.1', '::1'):
        raise HTTPException(403, '仅允许本机管理 GPU 进程')


@router.post('/gpu/preview')
def gpu_preview(request: Request):
    _local(request)
    return gpu_processes.preview()


@router.post('/gpu/terminate')
def gpu_terminate(request: Request, body: GpuConfirmation, jobs=Depends(get_jobs)):
    _local(request)
    if not body.confirm:
        raise ValueError('请确认关闭列表中的 GPU 进程')
    with hardware_lock:
        require_idle_hardware(jobs)
        return gpu_processes.terminate(body.ticket)
