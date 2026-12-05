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


class TimerMark(BaseModel):
    """计时 start/stop 的可选时刻（naive UTC ISO，缺省服务端当前时刻）。

    离线入队时由客户端捕获当前时刻带上来（D-9）：重放若用服务器时间，
    离线计时的起始/结束时间会系统性错。aware 串在服务层归一成 naive UTC。
    """

    at: Optional[datetime] = None


class SubtaskCreate(BaseModel):
    # 不用 min_length=1：空标题要回 SUBTASK_TITLE_REQUIRED（服务层 strip 后判），
    # pydantic 拦下的是无码 422，离线队列只能当成 SYNC_OP_INVALID 盲重试。
    title: str = Field(default="", max_length=300)


class SubtaskPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    done: Optional[bool] = None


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
    owner_id: Optional[int] = Field(
        default=None,
        description="代建归属人：仅 leader 可指向组内成员，缺省=自己（M-07）",
    )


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
    owner_id: Optional[int] = None  # M4a 第 3 步：M-05「每行 owner_id 属全员」的判据字段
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
    outcome_flags: Optional[dict] = None
    tags: List[str] = Field(default_factory=list)
    subtasks: List[SubtaskOut] = Field(default_factory=list)
    # TD-30 收口（B5，2026-12-04）：计时中状态 = started_at 非空且 ended_at 空，
    # 不露出它们前端只能关计时入口（B3 下线的根因）。
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


TaskItem = ApiResponse[TaskOut]
TaskListOut = ApiResponse[List[TaskOut]]
