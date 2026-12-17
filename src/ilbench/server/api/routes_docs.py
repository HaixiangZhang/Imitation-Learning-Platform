from pathlib import Path

from fastapi import APIRouter, HTTPException

from ...paths import PROJECT_ROOT, VAR_DIR
from ..services import docs_service
from .schemas_docs import DocSaveRequest

router = APIRouter(tags=['docs'])

DOCS_ROOT = PROJECT_ROOT / 'docs'
BACKUP_DIR = VAR_DIR / 'docs-backups'


def _relative(path: str) -> str:
    """备份路径尽量以项目根相对路径返回，方便前端直接展示。"""
    try:
        return Path(path).relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path


@router.get('/docs')
def docs():
    return {'files': docs_service.list_docs(DOCS_ROOT)}


@router.get('/docs/{name}')
def doc(name: str):
    try:
        return docs_service.read_doc(DOCS_ROOT, name)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/docs/{name}')
def save_doc(name: str, body: DocSaveRequest):
    try:
        result = docs_service.write_doc(DOCS_ROOT, name, body.content, BACKUP_DIR)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {'ok': True, **result, 'backup': _relative(result['backup'])}
