"""assistant 域请求模型（M4b-A，AI助手与数据管理 §4.1 / §4.2）。

响应统一走服务层 serialize（与既有域口径一致），这里只约束**入参**。
"""

from typing import Optional

from pydantic import BaseModel, Field


class ChatStreamRequest(BaseModel):
    """SSE 对话入参（§4.2）：新会话可省略 conversation_id。"""

    conversation_id: Optional[int] = None
    query: str = Field(min_length=1, max_length=4000)
    use_rag: bool = True


class ConversationCreateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)


class ConversationPatchRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ToolRejectRequest(BaseModel):
    """拒绝工具：reason 仅留档（脱敏进 tool_result，不落消息正文）。"""

    reason: Optional[str] = Field(default=None, max_length=200)