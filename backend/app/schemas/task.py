"""任务 schema。

PATCH 用 exclude_unset 保留「显式 null」语义：
    {"due_date": null}  → 清空截止日期（修复旧实现无法置空的 D8）
    {}                  → 不改任何字段
"""
from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ApiResponse

TaskStatus = Literal["todo", "doing", "blocked", "done", "note", "archived"]
TaskPriority = Literal["urgent", "important", "normal", "low"]


class SubtaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    done: bool = False
    sort_order: int = 0


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    detail: Optional[str] = None
    status: TaskStatus = "todo"
    priority: TaskPriority = "normal"
    work_date: Optional[date] = None
    due_date: Optional[date] = None
    project_id: Optional[int] = None
    project: Optional[str] = Field(default=None, max_length=120, description="兼容旧写法：传项目名")
    link: Optional[str] = None
    external_ref: Optional[str] = None
    plan_min: Optional[int] = 0
    is_key: Optional[bool] = False
    tags: List[str] = Field(default_factory=list)
    outcome_flags: Optional[dict] = None
    source: Optional[str] = None
    source_ref: Optional[str] = None
    client_uuid: Optional[str] = Field(default=None, max_length=36, description="前端本地 id")


class TaskPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    detail: Optional[str] = None
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    work_date: Optional[date] = None
    due_date: Optional[date] = None
    project_id: Optional[int] = None
    link: Optional[str] = None
    external_ref: Optional[str] = None
    plan_min: Optional[int] = None
    spent_min: Optional[int] = None
    is_key: Optional[bool] = None
    sort_order: Optional[int] = None
    outcome_flags: Optional[dict] = None
    tags: Optional[List[str]] = None
    base_version: Optional[int] = Field(default=None, description="乐观锁：与服务端 version 不符则 409")


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    detail: Optional[str] = None
    status: str
    priority: str
    work_date: Optional[date] = None
    due_date: Optional[date] = None
    project_id: Optional[int] = None
    project: Optional[str] = None
    link: Optional[str] = None
    external_ref: Optional[str] = None
    source: Optional[str] = None
    plan_min: int = 0
    spent_min: int = 0
    is_key: bool = False
    sort_order: int = 0
    # `serialize()` 一直在输出这一列，但模型里没有它 → FastAPI 按 response_model
    # 静默过滤掉，打完标回不到前端（M1 成果卡的写链路必需，2026-12-03 补）。
    # 同类缺失还有 started_at / ended_at，那个要改前端类型，不本轮动。
    outcome_flags: Optional[dict] = None
    tags: List[str] = Field(default_factory=list)
    subtasks: List[SubtaskOut] = Field(default_factory=list)
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


TaskItem = ApiResponse[TaskOut]
TaskListOut = ApiResponse[List[TaskOut]]
