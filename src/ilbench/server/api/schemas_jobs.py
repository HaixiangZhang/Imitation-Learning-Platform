from typing import Any

from pydantic import BaseModel, Field


class JobPage(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0
    limit: int = 50
    offset: int = 0


class JobDetailResponse(BaseModel):
    job: dict[str, Any]
    log: str = ''
    log_size: int = 0
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)


class JobResultResponse(BaseModel):
    available: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None
