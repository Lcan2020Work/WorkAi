"""legacy 工作记录 / 子任务 / 模板 / 统计的模型。

`/logs` 写路由已退役（TD-32），`LogCreate/LogUpdate/SubtaskCreate/SubtaskUpdate/
FocusAdd` 随请求模型一并删除；保留的只有只读出参形状与模板、统计模型。
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

LogType = Literal["done", "doing", "todo", "blocked", "note"]
Priority = Literal["urgent", "important", "normal"]
Recur = Literal["daily", "weekly"]


class SubtaskOut(BaseModel):
    id: int
    log_id: int
    title: str
    done: int
    created_at: str


class LogOut(BaseModel):
    id: int
    date: str
    project: str
    title: str
    detail: str
    type: LogType
    priority: str
    created_at: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    duration_min: int = 0
    due_date: Optional[str] = None
    link: Optional[str] = None
    tags: list[str] = []
    subtasks: list[SubtaskOut] = []
    source_template_id: Optional[int] = None


class TodayStats(BaseModel):
    total: int
    by_type: dict[str, int]
    focus_min: int = 0


class DayStats(BaseModel):
    date: str
    total: int
    done: int
    focus_min: int


class WeekStats(BaseModel):
    days: list[DayStats]
    by_type: dict[str, int]
    focus_total: int


class TemplateCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    recur: Recur
    type: LogType = "todo"
    project: str = ""
    priority: Priority = "normal"
    weekday: Optional[int] = Field(default=None, ge=0, le=6)


class TemplateUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    recur: Optional[Recur] = None
    type: Optional[LogType] = None
    project: Optional[str] = None
    priority: Optional[Priority] = None
    weekday: Optional[int] = Field(default=None, ge=0, le=6)
    active: Optional[bool] = None


class TemplateOut(BaseModel):
    id: int
    title: str
    type: str
    project: str
    priority: str
    recur: str
    weekday: Optional[int] = None
    active: int
    created_at: str
