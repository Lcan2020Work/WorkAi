"""信息域 schema（M2-A）：captures / materials / events。

时区口径与 `/tasks` 一致：时刻型字段（`start_at` / `end_at` / 时间戳）是 naive UTC 串
（前端 `asUtcDate` 负责补标记）；`date` 型查询参数是本地日历日。aware 串由服务层
归一成 naive UTC（与 `timer` 的 `_utc_naive` 同一条纪律，ADR-011）。

PATCH 一律 `exclude_unset`：`{}` 不改任何字段，`{"url": null}` 显式清空。
"""

from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ApiResponse
from app.shared.tags import TagListCompat

CaptureKind = Literal["text", "link"]
CaptureStatus = Literal["pending", "filed", "discarded"]
MaterialKind = Literal["link", "file", "note"]
MaterialStatus = Literal["inbox", "active", "archived"]
EventStatus = Literal["planned", "done", "canceled"]
RecurrenceFreq = Literal["daily", "weekly", "monthly"]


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
class MaterialCreate(TagListCompat, BaseModel):
    kind: MaterialKind = "note"
    title: str = Field(default="", max_length=300)
    url: Optional[str] = Field(default=None, max_length=1000)
    file_root_id: Optional[int] = None
    rel_path: Optional[str] = Field(default=None, max_length=1000)
    body: Optional[str] = None
    # TD-36：List[str]（关联表）；legacy 逗号串由 TagListCompat 拆解
    tags: Optional[List[str]] = Field(default=None, description="标签列表；None=不设、[]=清空（PATCH）")
    source: Optional[str] = Field(default=None, max_length=16)
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class MaterialPatch(TagListCompat, BaseModel):
    # kind 不在 patchable 白名单（D-22）：换类型 = 新建 + 归档旧行。
    # 声明到 schema 只为让服务层回 MATERIAL_KIND_IMMUTABLE（否则被 pydantic 静默忽略）
    kind: Optional[str] = None
    title: Optional[str] = Field(default=None, max_length=300)
    url: Optional[str] = Field(default=None, max_length=1000)
    file_root_id: Optional[int] = None
    rel_path: Optional[str] = Field(default=None, max_length=1000)
    body: Optional[str] = None
    tags: Optional[List[str]] = None  # None=不动、[]=清空（与任务域同口径）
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
    tags: List[str] = Field(default_factory=list)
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
    recurrence_id: Optional[int] = None
    occurrence_date: Optional[date] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


EventItem = ApiResponse[EventOut]
EventListOut = ApiResponse[List[EventOut]]


# ── recurrences（TD-37：重复规则，物化展开为 events）────────────────────
class RecurrenceCreate(BaseModel):
    # freq/interval/byweekday/month_day 的语义校验在服务层（回 RECURRENCE_* 错误码，
    # 与 capture/material 同一条纪律：不用 pydantic 无码 422 拦截业务规则）
    title: str = Field(default="", max_length=300)
    freq: Optional[str] = None
    interval: Optional[int] = None
    byweekday: Optional[str] = Field(default=None, max_length=32, description="0-6 逗号分隔，0=周一")
    month_day: Optional[int] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    all_day: bool = False
    location: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = None
    task_id: Optional[int] = None
    until_date: Optional[date] = None


class RecurrencePatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    freq: Optional[str] = None
    interval: Optional[int] = None
    byweekday: Optional[str] = Field(default=None, max_length=32)
    month_day: Optional[int] = None
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    all_day: Optional[bool] = None
    location: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = None
    task_id: Optional[int] = None
    until_date: Optional[date] = None
    base_version: Optional[int] = None


class RecurrenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: Optional[int] = None
    title: str
    freq: str
    interval: int = 1
    byweekday: Optional[str] = None
    month_day: Optional[int] = None
    start_at: datetime
    end_at: Optional[datetime] = None
    all_day: bool = False
    location: Optional[str] = None
    note: Optional[str] = None
    task_id: Optional[int] = None
    until_date: Optional[date] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


RecurrenceItem = ApiResponse[RecurrenceOut]
RecurrenceListOut = ApiResponse[List[RecurrenceOut]]
RecurrenceDeleteMode = Literal["future", "all"]


# ── files（M2-C，LOCAL-BRIDGE §四/§七/§八）─────────────────────────────
class FileRootRegister(BaseModel):
    """登记同步：path/realpath 由主进程系统对话框产生后回传（D-14）。"""

    path: str = Field(max_length=500)
    realpath: Optional[str] = Field(default=None, max_length=500)
    label: Optional[str] = Field(default=None, max_length=120)


class FileNodeEntry(BaseModel):
    """扫描单条元数据（只索引名字与大小，不读内容，D-16）。"""

    rel_path: str = Field(max_length=1000)
    name: str = Field(max_length=255)
    is_dir: bool = False
    size: Optional[int] = Field(default=None, ge=0)
    mtime: Optional[datetime] = None


class FileIndexSubmit(BaseModel):
    """分页提交一批扫描结果。

    - full（缺省，兼容旧客户端）：M2-C 全量语义，final=True 时删除本轮未出现的行（全量 diff）；
    - incremental（TD-33）：桌面桥按目录 mtime 游标只回传变更行 + removed 删除清单，
      final 不再做全量 diff——未提交的行**保持不动**（删除由游标保证不漏报）。
    """

    root_id: int
    scan_started_at: Optional[datetime] = None
    final: bool = False
    mode: Literal["full", "incremental"] = "full"
    entries: List[FileNodeEntry] = Field(default_factory=list)
    # 单批删除清单上限与 entries 同量级（桥按页分片下发）
    removed: List[str] = Field(default_factory=list, max_length=2000)


class FileAuditReport(BaseModel):
    """桥操作审计上报（§八）：detail 不含完整路径，op/result 服务层再校验一次。"""

    op: Literal["open-path", "show-item", "list", "scan", "remove-root"]
    result: Literal["ok", "denied"]
    code: Optional[str] = Field(default=None, max_length=64)
    root_label: Optional[str] = Field(default=None, max_length=120)
    rel_path: Optional[str] = Field(default=None, max_length=1000)


class FileRootOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: Optional[int] = None
    label: str
    path: str
    realpath: str
    status: str
    stale: bool = False
    last_scan_at: Optional[datetime] = None
    node_count: int = 0


FileRootItem = ApiResponse[FileRootOut]
FileRootListOut = ApiResponse[List[FileRootOut]]