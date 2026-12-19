from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from ..deps import get_jobs, get_stream, hardware_lock, uses_hardware
from ...stream.service import StreamService
from ..services.job_service import JobService

router = APIRouter(tags=['stream'])


def _recording(jobs: JobService) -> bool:
    return any(job['status'] == 'running' and uses_hardware(job) for job in jobs.list())


@router.get('/stream')
def stream_info(service: StreamService = Depends(get_stream), jobs: JobService = Depends(get_jobs)):
    return {**service.info(), 'occupied': service.mode == 'local' and _recording(jobs)}


@router.get('/stream/{camera}/snapshot')
def snapshot(camera: str, service: StreamService = Depends(get_stream)):
    data = service.snapshot(camera)
    if data is None:
        raise HTTPException(404, 'no frame yet')
    return Response(content=data, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@router.get('/stream/{camera}/mjpeg')
def mjpeg(
    camera: str,
    request: Request,
    service: StreamService = Depends(get_stream),
    jobs: JobService = Depends(get_jobs),
):
    with hardware_lock:
        if service.mode == 'local' and _recording(jobs):
            raise HTTPException(409, 'camera is used by a running record or live inference job; stop recording or use push mode')
        lease = service.add_viewer(camera)
    return StreamingResponse(
        service.mjpeg(camera, request, lease),
        media_type='multipart/x-mixed-replace; boundary=frame',
        headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
    )


@router.post('/stream/{camera}/frames')
async def ingest(camera: str, request: Request, service: StreamService = Depends(get_stream)):
    data = await request.body()
    return service.ingest(
        camera,
        data,
        request.headers.get('x-stream-token'),
        request.headers.get('origin'),
    )
