"""数据集质量报告的响应模型。"""

from typing import Any

from pydantic import BaseModel, Field


class DatasetQualityResponse(BaseModel):
    """只读质量报告：文件缺失时对应字段为 null，原因写入 warnings。"""

    path: str = ''
    exists: bool = False
    source: str | None = None
    message: str = ''
    quality: dict[str, Any] | None = None
    manifest: dict[str, Any] | None = None
    split: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
