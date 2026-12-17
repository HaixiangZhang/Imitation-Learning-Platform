from typing import Literal

from pydantic import BaseModel, Field, StrictBool


class TeleopStartRequest(BaseModel):
    # 省略时取 configs/teleop/default.yaml 的 mode / execute。
    mode: Literal['leader', 'keyboard', 'hybrid'] | None = None
    execute: StrictBool | None = None
    confirm: StrictBool = False


class TeleopStepRequest(BaseModel):
    joints: dict[str, float] = Field(default_factory=dict)
