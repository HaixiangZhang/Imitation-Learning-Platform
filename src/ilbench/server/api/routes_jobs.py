import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..deps import get_jobs, get_stream, hardware_lock, require_idle_hardware
from ..jobs.logs import LogReader, file_size, metrics
from ...paths import resolve_path
from ..services.job_service import JobService, build_command, open_terminal
from ...stream.service import StreamService
from .schemas import CommandRequest, DeleteJobsRequest, GripperRequest, LaunchRequest, StopRequest
from .schemas_jobs import JobDetailResponse, JobPage, JobResultResponse, JobSummary

router = APIRouter(tags=['jobs'])

DEFAULT_PAGE = 50
MAX_PAGE = 200


@router.get('/jobs', response_model=list[JobSummary] | JobPage, response_model_exclude_unset=True)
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
    if body.execute_remote and (body.action != 'remote' or not body.confirm):
        raise ValueError('远程真机执行需要 action=remote 和 confirm=true')
    if body.remote_token is not None and body.action != 'remote':
        raise ValueError('仅 remote 任务可传 remote_token')
    args = (body.action, body.policy, body.overrides, body.trials, body.confirm)
    if body.action not in ('record', 'remote'):
        return service.launch(*args)
    with hardware_lock:
        service.check_launch(*args)
        require_idle_hardware(service)
        stream.stop()
        return service.launch(
            *args, execute_remote=body.execute_remote,
            remote_token=body.remote_token.get_secret_value() if body.remote_token is not None else None,
        )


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
        initial = service.get(ident)
    except FileNotFoundError as exc:
        raise HTTPException(404, 'job not found') from exc

    log_path = service.store.folder(ident) / 'console.log'

    output = resolve_path(initial['output'])
    metrics_path = output / 'metrics.jsonl'

    async def events():
        last_size = 0
        reader = LogReader(log_path, max(0, offset))
        try:
            while True:
                chunk = reader.read()
                if chunk:
                    yield 'data: ' + json.dumps({'chunk': chunk}, ensure_ascii=False) + '\n\n'
                    continue
                size = file_size(metrics_path)
                if size != last_size:
                    # 限制每次直播的读盘和传输量，结束时详情返回完整指标。
                    points = await asyncio.to_thread(metrics, output, recent=True)
                    yield 'event: metrics\ndata: ' + json.dumps(points, ensure_ascii=False) + '\n\n'
                    last_size = size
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
