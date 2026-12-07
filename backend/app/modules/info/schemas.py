"""信息域 schema（M2-A）：captures / materials / events。

时区口径与 `/tasks` 一致：时刻型字段（`start_at` / `end_at` / 时间戳）是 naive UTC 串
（前端 `asUtcDate` 负责补标记）；`date` 型查询参数是本地日历日。aware 串由服务层
归一成 naive UTC（与 `timer` 的 `_utc_naive` 同一条纪律，ADR-011）。

PATCH 一律 `exclude_unset`：`{}` 不改任何字段，`{"url": null}` 显式清空。
"""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ApiResponse

CaptureKind = Literal["text", "link"]
CaptureStatus = Literal["pending", "filed", "discarded"]
MaterialKind = Literal["link", "file", "note"]
MaterialStatus = Literal["inbox", "active", "archived"]
EventStatus = Literal["planned", "done", "canceled"]


# ── captures ────────────────────────────────────────────────────────────
class CaptureCreate(BaseModel):
    # 空内容要回 CAPTURE_CONTENT_REQUIRED（服务层 strip 后判），
    # 不用 min_length=1——pydantic 拦下的是无码 422，离线队列只能盲重试
    kind: CaptureKind = "text"
    content: str = Field(default="", max_length=5000)
    url: Optional[str] = Field(default=None, max_length=500)
    source: Optional[str] = Field(default=None, max_length=16)
    client_uuid: Optional[str] = Field(default=None, max_length=36, description="前端本地 id")


class CapturePatch(BaseModel):
    content: Optional[str] = Field(default=None, max_length=5000)
    url: Optional[str] = Field(default=None, max_length=500)
    # 声明 kind 只为让服务层回 CAPTURE_KIND_IMMUTABLE；pydantic 默认忽略未声明字段，
    # 不声明的话「改类型」会被静默吞掉且返回 200（信息管理 §三.1）
    kind: Optional[str] = None
    # status 只能单向 pending → filed/discarded（D-18），回退由服务层拦
    status: Optional[CaptureStatus] = None
    base_version: Optional[int] = None


class CaptureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: Optional[int] = None
    kind: str
    content: str
    url: Optional[str] = None
    status: str
    filed_as: Optional[str] = None
    filed_ref: Optional[str] = None
    source: str = "manual"
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


class FileToTaskBody(BaseModel):
    """转任务的可选覆盖：标题缺省取 content 首行，其余透传给 TaskCreate。"""

    title: Optional[str] = Field(default=None, max_length=300)
    project: Optional[str] = Field(default=None, max_length=120)
    priority: Optional[str] = None
    work_date: Optional[str] = None
    tags: List[str] = Field(default_factory=list)


CaptureItem = ApiResponse[CaptureOut]
CaptureListOut = ApiResponse[List[CaptureOut]]


# ── materials ───────────────────────────────────────────────────────────
class MaterialCreate(BaseModel):
    kind: MaterialKind = "note"
    title: str = Field(default="", max_length=300)
    url: Optional[str] = Field(default=None, max_length=1000)
    file_root_id: Optional[int] = None
    rel_path: Optional[str] = Field(default=None, max_length=1000)
    body: Optional[str] = None
    tags: Optional[str] = Field(default=None, max_length=200, description="逗号分隔（TD-36 legacy 口径）")
    source: Optional[str] = Field(default=None, max_length=16)
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class MaterialPatch(BaseModel):
    # kind 不在 patchable 白名单（D-22）：换类型 = 新建 + 归档旧行。
    # 声明到 schema 只为让服务层回 MATERIAL_KIND_IMMUTABLE（否则被 pydantic 静默忽略）
    kind: Optional[str] = None
    title: Optional[str] = Field(default=None, max_length=300)
    url: Optional[str] = Field(default=None, max_length=1000)
    file_root_id: Optional[int] = None
    rel_path: Optional[str] = Field(default=None, max_length=1000)
    body: Optional[str] = None
    tags: Optional[str] = Field(default=None, max_length=200)
    status: Optional[MaterialStatus] = None
    base_version: Optional[int] = None


class MaterialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: Optional[int] = None
    kind: str
    title: str
    url: Optional[str] = None
    file_root_id: Optional[int] = None
    rel_path: Optional[str] = None
    body: Optional[str] = None
    tags: Optional[str] = None
    source: str = "manual"
    status: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


MaterialItem = ApiResponse[MaterialOut]
MaterialListOut = ApiResponse[List[MaterialOut]]


# ── events ──────────────────────────────────────────────────────────────
class EventCreate(BaseModel):
    title: str = Field(default="", max_length=300)
    start_at: Optional[datetime] = None  # 必填校验在服务层（缺时给 EVENT_START_REQUIRED）
    end_at: Optional[datetime] = None
    all_day: bool = False
    location: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = None
    task_id: Optional[int] = None
    status: EventStatus = "planned"
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class EventPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    all_day: Optional[bool] = None
    location: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = None
    task_id: Optional[int] = None
    status: Optional[EventStatus] = None
    base_version: Optional[int] = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: Optional[int] = None
    title: str
    start_at: datetime
    end_at: Optional[datetime] = None
    all_day: bool = False
    location: Optional[str] = None
    note: Optional[str] = None
    task_id: Optional[int] = None
    status: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


EventItem = ApiResponse[EventOut]
EventListOut = ApiResponse[List[EventOut]]