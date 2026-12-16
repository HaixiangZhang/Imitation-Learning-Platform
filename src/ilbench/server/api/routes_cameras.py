from fastapi import APIRouter

from ..services import camera_service
from .schemas_cameras import CameraBindRequest, CameraTestRequest, CameraUnbindRequest

router = APIRouter(tags=['cameras'])


@router.get('/cameras/scan')
def scan():
    return camera_service.scan()


@router.post('/cameras/test')
def test(body: CameraTestRequest):
    return camera_service.test(body.device, body.width, body.height, body.fps)


@router.post('/cameras/bind')
def bind(body: CameraBindRequest):
    return camera_service.bind(
        body.name,
        body.device,
        body.width,
        body.height,
        body.fps,
        group=body.group,
        backend=body.backend,
    )


@router.post('/cameras/unbind')
def unbind(body: CameraUnbindRequest):
    return camera_service.unbind(body.name, group=body.group)
