from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr, StrictBool

Action = Literal['record', 'inspect', 'train', 'inference', 'evaluate', 'remote']
GripperCommand = Literal['open', 'close', 'toggle']


class GripperRequest(BaseModel):
    command: GripperCommand


class RecordControlRequest(BaseModel):
    action: Literal['hold', 'return', 'cancel', 'disable', 'next', 'retry', 'finish']
    token: str = ''
    confirm: StrictBool = False


class RecordStepRequest(BaseModel):
    joint: int = Field(strict=True, ge=0, le=6)
    direction: int = Field(strict=True, ge=-1, le=1)


class LaunchRequest(BaseModel):
    action: Action
    policy: str = 'bc'
    overrides: dict[str, Any] = Field(default_factory=dict)
    trials: str | None = None
    confirm: StrictBool = False
    local_mode: Literal['offline', 'preview', 'execute'] = 'offline'
    execute_remote: StrictBool = False
    remote_token: SecretStr | None = None


class ValidateRequest(BaseModel):
    policy: str = 'bc'
    overrides: dict[str, Any] = Field(default_factory=dict)


class CommandRequest(BaseModel):
    action: Action
    policy: str = 'bc'
    overrides: dict[str, Any] = Field(default_factory=dict)
    trials: str | None = None


class DatasetPreviewRequest(BaseModel):
    policy: str = 'bc'
    root: str | None = None


class StopRequest(BaseModel):
    id: str


class DeleteJobsRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)


class RemoteSettingsRequest(BaseModel):
    """远端推理服务的连接参数；缺省字段回落到 configs/remote/default.yaml。"""

    url: str | None = None
    token: str | None = None
    timeout_s: float | None = Field(default=None, gt=0)


class ConfigPreviewRequest(BaseModel):
    policy: str = 'bc'
    files: dict[str, str] = Field(default_factory=dict)


class ConfigPatchRequest(BaseModel):
    file: str
    path: str
    value: Any
    content: str | None = None


class ConfigSaveFile(BaseModel):
    path: str
    content: str
    hash: str


class ConfigSaveRequest(BaseModel):
    policy: str = 'bc'
    files: list[ConfigSaveFile] = Field(default_factory=list)
