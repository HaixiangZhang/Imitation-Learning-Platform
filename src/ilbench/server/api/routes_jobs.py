import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..deps import get_jobs, get_stream
from ..jobs.logs import LogReader
from ..services.job_service import JobService, build_command, open_terminal
from ...stream.service import StreamService
from .schemas import CommandRequest, DeleteJobsRequest, GripperRequest, LaunchRequest, StopRequest
from .schemas_jobs import JobDetailResponse, JobPage, JobResultResponse

router = APIRouter(tags=['jobs'])

DEFAULT_PAGE = 50
MAX_PAGE = 200


@router.get('/jobs', response_model=None)
def list_jobs(
    action: str | None = None,
    status: str | None = None,
    policy: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=MAX_PAGE),
    offset: int = Query(default=0, ge=0),
    service: JobService = Depends(get_jobs),
):
    """任务列表。

    不带 `limit`/`offset` 时返回完整数组（兼容旧前端）；带分页参数时返回
    `{items, total, limit, offset}`，`action`/`status`/`policy` 始终生效。
    """
    jobs = service.list(action=action, status=status, policy=policy)
    if limit is None and offset == 0:
        return jobs
    size = limit or DEFAULT_PAGE
    return JobPage(items=jobs[offset:offset + size], total=len(jobs), limit=size, offset=offset)


@router.get('/jobs/{ident}', response_model=JobDetailResponse)
def get_job(ident: str, service: JobService = Depends(get_jobs)):
    try:
        return service.detail(ident)
    except FileNotFoundError as exc:
        raise HTTPException(404, 'job not found') from exc


@router.get('/detail', response_model=JobDetailResponse)
def detail(id: str, service: JobService = Depends(get_jobs)):
    return get_job(id, service)


@router.post('/launch')
def launch(
    body: LaunchRequest,
    service: JobService = Depends(get_jobs),
    stream: StreamService = Depends(get_stream),
):
    if body.action == 'record':
        # 先做只读校验：未确认或参数非法的请求不能打断正在观看的相机预览。
        service.check_launch(body.action, body.policy, body.overrides, body.trials, body.confirm)
        stream.stop()
    return service.launch(body.action, body.policy, body.overrides, body.trials, body.confirm)


@router.post('/command')
def command(body: CommandRequest):
    argv, display = build_command(body.action, body.policy, body.overrides, body.trials)
    return {'argv': argv, 'display': display}


@router.post('/terminal')
def terminal(body: CommandRequest):
    argv, display = build_command(body.action, body.policy, body.overrides, body.trials)
    return {'ok': True, 'terminal': open_terminal(argv), 'display': display}


@router.post('/stop')
def stop(body: StopRequest, service: JobService = Depends(get_jobs)):
    try:
        service.stop(body.id)
    except KeyError as exc:
        raise HTTPException(404, 'job not running') from exc
    return {'ok': True}


@router.post('/jobs/{ident}/stop')
def stop_job(ident: str, service: JobService = Depends(get_jobs)):
    return stop(StopRequest(id=ident), service)


@router.post('/jobs/{ident}/gripper')
def gripper(ident: str, body: GripperRequest, service: JobService = Depends(get_jobs)):
    try:
        return service.set_gripper(ident, body.command)
    except FileNotFoundError as exc:
        raise HTTPException(404, 'job not found') from exc


@router.post('/jobs/delete')
def delete_jobs(body: DeleteJobsRequest, service: JobService = Depends(get_jobs)):
    """批量删除运行记录；运行中与不存在的任务分别跳过并给出原因。"""
    if not body.ids:
        raise ValueError('ids 不能为空')
    return service.delete(body.ids)


@router.get('/jobs/{ident}/result', response_model=JobResultResponse)
def job_result(ident: str, service: JobService = Depends(get_jobs)):
    try:
        return service.result(ident)
    except FileNotFoundError as exc:
        raise HTTPException(404, 'job not found') from exc


@router.get('/jobs/{ident}/logs')
async def stream_logs(ident: str, offset: int = 0, service: JobService = Depends(get_jobs)):
    try:
        service.get(ident)
    except FileNotFoundError as exc:
        raise HTTPException(404, 'job not found') from exc

    log_path = service.store.folder(ident) / 'console.log'

    async def events():
        reader = LogReader(log_path, max(0, offset))
        try:
            while True:
                chunk = reader.read()
                if chunk:
                    yield 'data: ' + json.dumps({'chunk': chunk}, ensure_ascii=False) + '\n\n'
                    continue
                job = service.get(ident)
                if job['status'] != 'running':
                    pending = reader.finish()
                    if pending:
                        yield 'data: ' + json.dumps({'chunk': pending}, ensure_ascii=False) + '\n\n'
                    yield 'event: end\ndata: ' + json.dumps(
                        {'status': job['status']}, ensure_ascii=False
                    ) + '\n\n'
                    break
                await asyncio.sleep(0.8)
        finally:
            reader.close()

    return StreamingResponse(
        events(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )
