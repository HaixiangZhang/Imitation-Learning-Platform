from typing import Any

from pydantic import BaseModel, Field


class HardwarePreflightRequest(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)
