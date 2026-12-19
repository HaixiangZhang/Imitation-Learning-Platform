"""Persist only typed dimensions in the frontend's fixed JSON source file."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ...paths import PROJECT_ROOT

router = APIRouter(tags=['layout'])
_lock = Lock()
Page = Literal['/', '/setup', '/record', '/inspect', '/train', '/inference', '/evaluate', '/jobs', '/config']
PanelId = Annotated[str, Field(pattern=r'^[a-z][a-z0-9-]{0,47}$')]


class LayoutModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Size(LayoutModel):
    width: int | None = Field(default=None, ge=1, le=10000)
    height: int | None = Field(default=None, ge=1, le=20000)


class PageLayout(LayoutModel):
    split: int | None = Field(default=None, ge=280, le=2000)
    tuningWidth: int | None = Field(default=None, ge=240, le=2000)
    folded: bool = False
    panels: dict[PanelId, Size] = Field(max_length=64)


class Defaults(LayoutModel):
    start: Page = "/"
    width: int = Field(ge=168, le=360)
    collapsed: bool
    pages: dict[Page, PageLayout]


class SaveLayout(LayoutModel):
    page: Page
    width: int = Field(ge=168, le=360)
    collapsed: bool
    layout: PageLayout
    changes: dict[Page, PageLayout] = Field(default_factory=dict)


def _source() -> Path:
    path = PROJECT_ROOT / 'web/src/layout.defaults.json'
    if path.resolve() != path or not path.is_file():
        raise HTTPException(409, '未找到可写的布局源码文件，请检查 web/src/layout.defaults.json')
    return path


def _read(path: Path) -> Defaults:
    try:
        return Defaults.model_validate_json(path.read_bytes())
    except (ValidationError, OSError) as exc:
        raise HTTPException(409, '无法读取布局源码，请检查文件内容和权限') from exc


@router.get('/layout')
def read_layout() -> Defaults:
    return _read(_source())


@router.post('/layout')
def save_layout(change: SaveLayout) -> Defaults:
    with _lock:
        path = _source()
        defaults = _read(path)
        defaults.width = change.width
        defaults.collapsed = change.collapsed
        defaults.start = change.page
        defaults.pages.update(change.changes)
        defaults.pages[change.page] = change.layout
        tmp = None
        try:
            with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as out:
                tmp = Path(out.name)
                out.write(defaults.model_dump_json(indent=2, exclude_none=True, exclude_defaults=True) + '\n')
            tmp.chmod(path.stat().st_mode & 0o666)
            os.replace(tmp, path)
        except OSError as exc:
            raise HTTPException(409, '无法写入布局源码，请检查 web/src 目录权限') from exc
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
        return defaults
