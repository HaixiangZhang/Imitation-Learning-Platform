from pydantic import BaseModel


class DocSaveRequest(BaseModel):
    """文档保存请求；``content`` 不是字符串时由 pydantic 返回 422。"""

    content: str
