from typing import Literal

from pydantic import BaseModel, Field


class TeleopStartRequest(BaseModel):
    # 省略时取 configs/teleop/default.yaml 的 mode / execute。
    mode: Literal['leader', 'keyboard'] | None = None
    execute: bool | None = None
    confirm: bool = False


class TeleopStepRequest(BaseModel):
    joints: dict[str, float] = Field(default_factory=dict)
