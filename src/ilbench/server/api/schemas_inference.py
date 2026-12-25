from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr, StrictBool

from .schemas import RemoteSettingsRequest


class RemotePredictRequest(RemoteSettingsRequest):
    capture: StrictBool = False
    preview_low_bandwidth: StrictBool | None = None
    observations: dict[str, Any] = Field(default_factory=dict)


class HostConnection(BaseModel, extra='forbid'):
    role: Literal['host']
    target: str = Field(min_length=1, max_length=255)
    local_port: int | None = Field(default=None, strict=True, ge=1, le=65535)


class ServerConnection(BaseModel, extra='forbid'):
    role: Literal['server']
    policy: str = Field(pattern='^[a-zA-Z0-9_-]+$', max_length=80)
    checkpoint: str = Field(min_length=1, max_length=4096)
    device: Literal['cpu', 'cuda']
    token: SecretStr = Field(max_length=4096)


class StopConnection(BaseModel, extra='forbid'):
    role: Literal['server', 'host']


class PairInvite(BaseModel, extra='forbid'):
    address: str = Field(max_length=15)
    ssh_port: int = Field(default=22, strict=True, ge=1, le=65535)


class PairJoin(BaseModel, extra='forbid'):
    code: SecretStr = Field(min_length=1, max_length=4096)


class PairApprove(BaseModel, extra='forbid'):
    fingerprint: str = Field(min_length=1, max_length=80)
