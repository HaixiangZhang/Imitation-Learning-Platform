from pydantic import BaseModel, Field


class CameraTestRequest(BaseModel):
    device: str
    width: int | None = None
    height: int | None = None
    fps: float | None = None


class CameraBindRequest(BaseModel):
    name: str
    device: str
    width: int
    height: int
    fps: float
    group: str | None = None
    backend: int = Field(default=200, ge=0)


class CameraUnbindRequest(BaseModel):
    name: str
    group: str | None = None
