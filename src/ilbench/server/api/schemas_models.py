from pydantic import BaseModel, Field


class ModelApplyRequest(BaseModel):
    policy: str
    path: str | None = None
    save: bool = True


class RecommendRequest(BaseModel):
    policy: str
    pretrained: str | None = None
    root: str | None = None
    sharding: bool = Field(default=False, strict=True)
    allow_sharding: bool = Field(default=True, strict=True)
    train_fraction: float | None = Field(default=None, gt=0, lt=1)


class DependencyRequest(BaseModel, extra='forbid'):
    base: str
    dependency: str
