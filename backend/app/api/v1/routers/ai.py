"""AI 对话 / 简报 / 建议 / 报告接口。"""

from datetime import date, timedelta

from fastapi import APIRouter

from app.db import repository as repo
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


@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    reply, source = ai_service.chat(payload.query, repo.get_recent_logs(50))
    return ChatResponse(reply=reply, source=source)


@router.get("/briefing", response_model=BriefingResponse)
def briefing() -> BriefingResponse:
    content, source = ai_service.briefing(repo.get_open_logs())
    return BriefingResponse(content=content, source=source)


@router.post("/suggest", response_model=SuggestResponse)
def suggest(payload: SuggestRequest) -> SuggestResponse:
    tags, project, log_type, source = ai_service.suggest(payload.title, payload.detail)
    return SuggestResponse(tags=tags, project=project, type=log_type, source=source)


@router.post("/report", response_model=ReportResponse)
def report(payload: ReportRequest) -> ReportResponse:
    if payload.range == "day":
        logs = repo.list_logs(date_filter=date.today().strftime("%Y-%m-%d"), limit=200)
        focus = repo.get_today_stats()["focus_min"]
    else:
        start = (date.today() - timedelta(days=6)).strftime("%Y-%m-%d")
        logs = [l for l in repo.list_logs(limit=500) if l["date"] >= start]
        focus = repo.get_week_stats()["focus_total"]
    markdown, source = ai_service.report(payload.range, logs, focus)
    return ReportResponse(markdown=markdown, source=source)
