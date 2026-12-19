from typing import Literal

from pydantic import BaseModel, Field, StrictBool


class TeleopStartRequest(BaseModel):
    # 省略时取 configs/teleop/default.yaml 的 mode / execute。
    mode: Literal['leader', 'keyboard', 'hybrid'] | None = None
    execute: StrictBool | None = None
    confirm: StrictBool = False


class TeleopStepRequest(BaseModel):
    joints: dict[str, float] = Field(default_factory=dict)


class TeleopReturnSession(BaseModel):
    generation: int = Field(default=0, strict=True, ge=0)
    started_at: float = Field(strict=True, gt=0, allow_inf_nan=False)


class TeleopReturnRequest(TeleopReturnSession):
    confirm: StrictBool


class TeleopSettingsRequest(BaseModel):
    revision: str = Field(min_length=64, max_length=64)
    changes: dict[str, int | float] = Field(min_length=1)
    model_config = {'strict': True, 'allow_inf_nan': False, 'extra': 'forbid'}
