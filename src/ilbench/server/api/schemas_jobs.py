from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobSummary(BaseModel):
    # Preserve runner-specific fields and allow records predating policy/command.
    model_config = ConfigDict(extra='allow')

    id: str
    action: str
    status: str
    created: float
    output: str
    policy: str = Field(default_factory=str)
    command: list[str] = Field(default_factory=list)
    returncode: int | None = None
    gripper: str | None = None
    git_commit: str | None = None
    config_hash: str | None = None
    dataset_fingerprint: str | None = None


class JobPage(BaseModel):
    items: list[JobSummary]
    total: int
    limit: int
    offset: int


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
