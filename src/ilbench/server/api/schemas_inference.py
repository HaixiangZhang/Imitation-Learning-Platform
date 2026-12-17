from typing import Any

from pydantic import Field

from .schemas import RemoteSettingsRequest


class RemotePredictRequest(RemoteSettingsRequest):
    observations: dict[str, Any] = Field(default_factory=dict)
