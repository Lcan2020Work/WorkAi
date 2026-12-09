"""AI 助手路由（M4b-A，AI助手与数据管理 §4.1）。

权限：全部挂 `ai:use` 起手；工具执行在服务层叠加业务权限点（§4.3）。
SSE：`POST /assistant/chat/stream` 返回 text/event-stream（fetch + ReadableStream 消费）。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.core.deps import get_uow
from app.core.policies import require
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.assistant import service
from app.modules.assistant.schemas import (
    ChatStreamRequest,
    ConversationCreateRequest,
    ConversationPatchRequest,
    ToolRejectRequest,
)
from app.schemas.common import PageMeta, ok

router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    user: User = Depends(require("ai:use")),
) -> StreamingResponse:
    """SSE 流式对话：meta → delta* / tool_call → done（心跳 15s）。"""
    return StreamingResponse(
        service.sse_chat_stream(user, payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # M5 nginx：proxy_buffering off 的服务端侧兜底
        },
    )


@router.get("/conversations")
def list_conversations(
    cursor: Optional[str] = None,
    size: int = Query(default=service.CONVERSATION_PAGE_SIZE, ge=1, le=100),
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    items, next_cursor = service.list_conversations(uow, user, cursor=cursor, size=size)
    return ok(items, PageMeta(next_cursor=next_cursor, page_size=size))


@router.post("/conversations", status_code=201)
def create_conversation(
    payload: Optional[ConversationCreateRequest] = None,
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    title = payload.title if payload else None
    return ok(service.create_conversation(uow, user, title))


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: int,
    cursor: Optional[int] = None,
    size: int = Query(default=service.MESSAGE_PAGE_SIZE, ge=1, le=200),
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    return ok(service.get_conversation_detail(uow, user, conversation_id, cursor=cursor, size=size))


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: int,
    payload: ConversationPatchRequest,
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    return ok(service.rename_conversation(uow, user, conversation_id, payload.title))


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: int,
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> dict:
    service.delete_conversation(uow, user, conversation_id)
    return ok(None)


@router.post("/tool-calls/{tool_call_id}/confirm")
def confirm_tool_call(
    tool_call_id: str,
    user: User = Depends(require("ai:use")),
) -> dict:
    """确认并执行（幂等）：服务层自管事务与审计顺序，不用请求级 UoW。"""
    return ok(service.confirm_tool(user, tool_call_id))


@router.post("/tool-calls/{tool_call_id}/reject")
def reject_tool_call(
    tool_call_id: str,
    payload: Optional[ToolRejectRequest] = None,
    user: User = Depends(require("ai:use")),
) -> dict:
    reason = payload.reason if payload else None
    return ok(service.reject_tool(user, tool_call_id, reason))