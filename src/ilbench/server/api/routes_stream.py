from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from ..deps import get_jobs, get_stream
from ...stream.service import StreamService
from ..services.job_service import JobService

router = APIRouter(tags=['stream'])


def _recording(jobs: JobService) -> bool:
    return any(job['status'] == 'running' and job['action'] in ('record', 'remote') for job in jobs.list())


@router.get('/stream')
def stream_info(service: StreamService = Depends(get_stream)):
    return service.info()


@router.get('/stream/{camera}/snapshot')
def snapshot(camera: str, service: StreamService = Depends(get_stream)):
    data = service.snapshot(camera)
    if data is None:
        raise HTTPException(404, 'no frame yet')
    return Response(content=data, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@router.get('/stream/{camera}/mjpeg')
async def mjpeg(
    camera: str,
    request: Request,
    service: StreamService = Depends(get_stream),
    jobs: JobService = Depends(get_jobs),
):
    if service.mode == 'local' and _recording(jobs):
        raise HTTPException(409, 'camera is used by a running record or remote job; stop recording or use push mode')
    service.ensure(camera)
    return StreamingResponse(
        service.mjpeg(camera, request),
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
