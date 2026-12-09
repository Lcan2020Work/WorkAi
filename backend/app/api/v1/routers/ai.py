"""AI 对话 / 简报 / 建议 / 报告接口（存量保留一个版本，§4.1）。

M4b-A 数据源切换：`/ai/chat`、`/ai/briefing`、`/ai/report` 自本节起改读
**tasks 新口径**（构造与 legacy logs 同构的伪记录喂给 `ai_service`，响应结构不变）；
legacy `/logs` 读方清零后再评估 TD-32。
"""

from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from app.core import clock
from app.core.deps import get_uow
from app.core.policies import require
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.assistant import service as assistant_service
from app.schemas.chat import (
    BriefingResponse,
    ChatRequest,
    ChatResponse,
    ReportRequest,
    ReportResponse,
    SuggestRequest,
    SuggestResponse,
)
from app.services import ai_service

router = APIRouter(prefix="/ai", tags=["ai"])


def _log_of(task: Any, *, status: str = "") -> Dict[str, Any]:
    """任务 → legacy logs 同构伪记录（date/type/project/title/due_date）。"""
    day = task.work_date or (task.created_at.date() if task.created_at else clock.local_today())
    return {
        "date": day.isoformat(),
        "type": status or task.status,
        "project": task.project.name if task.project else None,
        "title": task.title,
        "due_date": task.due_date.isoformat() if task.due_date else None,
    }


@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, user: User = Depends(require("ai:use"))) -> ChatResponse:
    reply, source = assistant_service.chat_once(user, payload.query)
    return ChatResponse(reply=reply, source=source)


@router.get("/briefing", response_model=BriefingResponse)
def briefing(
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> BriefingResponse:
    _, _, tasks = uow.tasks.open_until(int(user.id), clock.local_today(), limit=50)
    logs: List[Dict[str, Any]] = [_log_of(t) for t in tasks]
    content, source = ai_service.briefing(logs)
    return BriefingResponse(content=content, source=source)


@router.post("/suggest", response_model=SuggestResponse)
def suggest(payload: SuggestRequest) -> SuggestResponse:
    tags, project, log_type, source = ai_service.suggest(payload.title, payload.detail)
    return SuggestResponse(tags=tags, project=project, type=log_type, source=source)


@router.post("/report", response_model=ReportResponse)
def report(
    payload: ReportRequest,
    user: User = Depends(require("ai:use")),
    uow: UnitOfWork = Depends(get_uow),
) -> ReportResponse:
    owner_id = int(user.id)
    today = clock.local_today()
    if payload.range == "day":
        start, end = today, today
    else:
        start, end = clock.week_start(today), today
    start_utc, _ = clock.day_bounds_utc(start)
    _, end_utc = clock.day_bounds_utc(end)

    _, done_tasks = uow.tasks.done_between(owner_id, start_utc, end_utc, limit=200)
    _, _, open_tasks = uow.tasks.open_until(owner_id, today, limit=200)
    focus = uow.tasks.focus_between(owner_id, start, end)

    logs = [_log_of(t, status="done") for t in done_tasks] + [_log_of(t) for t in open_tasks]
    markdown, source = ai_service.report(payload.range, logs, focus)
    return ReportResponse(markdown=markdown, source=source)