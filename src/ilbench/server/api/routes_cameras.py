from fastapi import APIRouter, Depends

from ..deps import get_jobs, get_stream, hardware_lock, require_idle_hardware
from ..services import camera_service
from ...stream.service import StreamService
from .schemas_cameras import CameraBindRequest, CameraTestRequest, CameraUnbindRequest

router = APIRouter(tags=['cameras'])


@router.get('/cameras/scan')
def scan(jobs=Depends(get_jobs), stream: StreamService = Depends(get_stream)):
    with hardware_lock:
        require_idle_hardware(jobs)
        if stream.mode == 'local':
            stream.stop()
        return camera_service.scan()


@router.post('/cameras/test')
def test(body: CameraTestRequest, jobs=Depends(get_jobs), stream: StreamService = Depends(get_stream)):
    with hardware_lock:
        require_idle_hardware(jobs)
        if stream.mode == 'local':
            stream.stop()
        return camera_service.test(body.device, body.width, body.height, body.fps)


@router.post('/cameras/bind')
def bind(body: CameraBindRequest, jobs=Depends(get_jobs), stream: StreamService = Depends(get_stream)):
    with hardware_lock:
        require_idle_hardware(jobs)
        result = camera_service.bind(
            body.name,
            body.device,
            body.width,
            body.height,
            body.fps,
            group=body.group,
            backend=body.backend,
        )
        stream.reload_cameras()
        return result


@router.post('/cameras/unbind')
def unbind(body: CameraUnbindRequest, jobs=Depends(get_jobs), stream: StreamService = Depends(get_stream)):
    with hardware_lock:
        require_idle_hardware(jobs)
        result = camera_service.unbind(body.name, group=body.group)
        stream.reload_cameras()
        return result
