from fastapi import APIRouter, Body, Depends, HTTPException, Query


from ...paths import CONFIG_DIR
from ...stream.service import StreamService
from ..deps import get_stream
from ..services import config_editor_service, record_settings_service
from ..services.config_service import resolve
from .schemas import ConfigPatchRequest, ConfigPreviewRequest, ConfigSaveRequest, ValidateRequest

router = APIRouter(tags=['config'])


@router.get('/policies')
def policies():
    return sorted(path.stem for path in (CONFIG_DIR / 'policy').glob('*.yaml'))


@router.get('/config')
def config(policy: str = Query('bc')):
    return resolve(policy)[0]


@router.get('/config/workspace')
def workspace(policy: str = Query('bc')):
    return config_editor_service.workspace(policy)


@router.get('/record/settings')
def record_settings() -> dict:
    return record_settings_service.read()


@router.post('/record/settings')
def save_record_settings(revision: str = Body(...), changes: dict = Body(...)) -> dict:
    try:
        return record_settings_service.save(revision, changes)
    except config_editor_service.ConfigConflict as exc:
        raise HTTPException(409, '采集参数已更新，请刷新后重试') from exc


@router.post('/record/history/delete')
def delete_history(revision: str = Body(...), field: str = Body(...), value: str = Body(...),
                   confirm: bool = Body(False, strict=True)) -> dict:
    if not confirm:
        raise ValueError('请先确认删除历史项')
    try:
        return record_settings_service.delete_history(revision, field, value)
    except config_editor_service.ConfigConflict as exc:
        raise HTTPException(409, '采集历史已更新，请刷新后重试') from exc


@router.post('/config/preview')
def preview(body: ConfigPreviewRequest):
    try:
        return {'ok': True, **config_editor_service.preview(body.policy, body.files)}
    except ValueError as exc:
        return {'ok': False, 'error': str(exc)}


@router.post('/config/patch')
def patch(body: ConfigPatchRequest):
    return config_editor_service.patch(body.file, body.path, body.value, body.content)


@router.post('/config/save')
def save(body: ConfigSaveRequest, stream: StreamService = Depends(get_stream)):
    try:
        result = config_editor_service.save(body.policy, body.files)
    except config_editor_service.ConfigConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    stream.reload_cameras()
    return result


@router.get('/config/impact')
def impact(path: str = Query(...)):
    return config_editor_service.impact(path)


@router.post('/validate')
def validate(body: ValidateRequest):
    return resolve(body.policy, body.overrides)[0]
