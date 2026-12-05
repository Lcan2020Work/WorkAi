"""AI 对话 / 简报 / 建议 / 报告的请求与响应模型。"""

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.log import LogType


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


class ChatResponse(BaseModel):
    reply: str
    source: Literal["model", "mock"]


class BriefingResponse(BaseModel):
    content: str
    source: Literal["model", "mock"]


class SuggestRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    detail: str = ""


class SuggestResponse(BaseModel):
    tags: list[str]
    project: str
    type: LogType
    source: Literal["model", "mock"]


class ReportRequest(BaseModel):
    range: Literal["day", "week"] = "day"


class ReportResponse(BaseModel):
    markdown: str
    source: Literal["model", "mock"]
