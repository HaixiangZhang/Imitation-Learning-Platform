from typing import Any

from pydantic import Field, StrictBool

from .schemas import RemoteSettingsRequest


class RemotePredictRequest(RemoteSettingsRequest):
    capture: StrictBool = False
    observations: dict[str, Any] = Field(default_factory=dict)
