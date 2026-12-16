from fastapi import APIRouter

from ..services import preflight_service
from .schemas_hardware import HardwarePreflightRequest

router = APIRouter(tags=['hardware'])


@router.post('/hardware/preflight')
def preflight(body: HardwarePreflightRequest):
    return preflight_service.preflight(body.config)
