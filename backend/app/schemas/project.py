"""项目 schema（M1 只读，工作中心.md §四.4）。

时区约定与 `/tasks` 一致：`created_at` / `updated_at` 是库里存的 naive UTC 直出
（前端 `asUtcDate` 负责补标记）。**不要**改成带 `Z` 的字符串——`/overview` 里那样做
是因为它同时混了「本地日历日」和「UTC 时刻」两种值，而这里全是同步基准时间戳，
与 `TaskOut` 保持同形才能让前端复用同一套解析函数（TD-29 的教训是两处口径不一致，
不是「带 Z 才对」）。
"""

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ApiResponse


class ProjectStatsOut(BaseModel):
    """口径见 工作中心.md §四.4（TD-27 已锁）。"""

    total: int
    done: int
    doing: int
    blocked: int
    spent_min: int
    # 无分母 → null（前端「—」）而不是 0.0
    progress: Optional[float] = None
    # today 未注入时为 null：表示「没算」，不是「没有逾期」
    overdue_count: Optional[int] = None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: Optional[str] = None
    description: Optional[str] = None
    status: str
    color: Optional[str] = None
    root_path: Optional[str] = None
    open_command: Optional[str] = None
    owner_name: Optional[str] = None
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    version: int = 1
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    # Local Bridge 属 M2（需求 2）：字段有值 ≠ 按钮可用，前端按这个标志置灰。
    openable: bool = False
    stats: Optional[ProjectStatsOut] = None


ProjectItemOut = ApiResponse[ProjectOut]
ProjectListOut = ApiResponse[List[ProjectOut]]


# ── 写接口（M2-A：sync 协议认 entity:'project' 后解锁）────────────────────
class ProjectCreate(BaseModel):
    # 空名回 PROJECT_NAME_REQUIRED（服务层判），不用 min_length=1：
    # pydantic 拦下的是无码 422，离线队列只能盲重试
    name: str = Field(default="", max_length=120)
    code: Optional[str] = Field(default=None, max_length=32)
    description: Optional[str] = None
    status: str = "active"
    color: Optional[str] = Field(default=None, max_length=16)
    root_path: Optional[str] = Field(default=None, max_length=500)
    open_command: Optional[str] = Field(default=None, max_length=300)
    owner_name: Optional[str] = Field(default=None, max_length=64)
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    code: Optional[str] = Field(default=None, max_length=32)
    description: Optional[str] = None
    status: Optional[str] = None
    color: Optional[str] = Field(default=None, max_length=16)
    root_path: Optional[str] = Field(default=None, max_length=500)
    open_command: Optional[str] = Field(default=None, max_length=300)
    owner_name: Optional[str] = Field(default=None, max_length=64)
    start_date: Optional[date] = None
    target_date: Optional[date] = None
    base_version: Optional[int] = Field(default=None, description="乐观锁：与服务端 version 不符则 409")
