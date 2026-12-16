from pydantic import BaseModel


class ModelApplyRequest(BaseModel):
    policy: str
    path: str | None = None
    save: bool = True
