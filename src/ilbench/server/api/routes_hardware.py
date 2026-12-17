from fastapi import APIRouter, Depends

from ..deps import get_jobs, hardware_lock, require_idle_hardware

from ..services import preflight_service
from .schemas_hardware import HardwarePreflightRequest

router = APIRouter(tags=['hardware'])


@router.post('/hardware/preflight')
def preflight(body: HardwarePreflightRequest, jobs=Depends(get_jobs)):
    with hardware_lock:
        require_idle_hardware(jobs)
        return preflight_service.preflight(body.config)
