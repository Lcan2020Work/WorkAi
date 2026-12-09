"""个人中心与设置补齐 schema（M4b-E，AI助手与数据管理 §七）。

- PATCH /me/profile 用 `extra="forbid"`：username / role / primary_group 等
  不可自助修改的字段一出现就 422（静默忽略会让前端以为改成功了）；
- PUT /me/preferences 三键全量 + 未知键 422：偏好不是自由 JSON 桶，
  写库前的白名单收敛在 app/services/user_prefs.py（唯一真源）；
- HH:MM 校验复用 core.clock.HHMM_PATTERN（与 notify_schedule 同源）。
"""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.clock import HHMM_PATTERN
from app.schemas.common import ApiResponse


class ProfileOut(BaseModel):
    """GET /me/profile：档案可读面（username 只读、role/primary_group 只读）。"""

    id: int
    username: str
    display_name: str = ""
    email: Optional[str] = None
    phone: Optional[str] = None
    job_title: Optional[str] = None
    avatar: Optional[str] = None
    role: str
    primary_group_id: Optional[int] = None
    primary_group_name: str = ""
    last_login_at: Optional[datetime] = None


class ProfilePatch(BaseModel):
    """PATCH /me/profile：仅自助字段白名单（§七）。"""

    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = Field(default=None, max_length=64)
    email: Optional[str] = Field(default=None, max_length=160)
    phone: Optional[str] = Field(default=None, max_length=32)
    job_title: Optional[str] = Field(default=None, max_length=64)
    avatar: Optional[str] = Field(default=None, max_length=32)


ProfileItem = ApiResponse[ProfileOut]


class PreferencesOut(BaseModel):
    default_page: str = "/overview"
    card_order: List[str] = Field(default_factory=list)
    reminder_time: str = "09:30"


class PreferencesIn(BaseModel):
    """PUT /me/preferences：三键全量（default_page 白名单与 user_prefs 一致）。"""

    model_config = ConfigDict(extra="forbid")

    default_page: Literal["/overview", "/tasks/today", "/schedule"] = "/overview"
    card_order: List[str] = Field(default_factory=list, max_length=20)
    reminder_time: str = Field(default="09:30", pattern=HHMM_PATTERN)


PreferencesItem = ApiResponse[PreferencesOut]


class UsageCounts(BaseModel):
    """成就与用量：本人行数切片（§七「不新造聚合」）。"""

    tasks: int = 0
    time_entries: int = 0
    captures: int = 0
    materials: int = 0
    events: int = 0
    reviews: int = 0
    documents: int = 0
    experiences: int = 0


UsageItem = ApiResponse[UsageCounts]


class AiProviderOut(BaseModel):
    """GET /settings/ai：真值来自 .env，网页只读掩码（D-18：网页不写 key）。"""

    configured: bool
    base_url: str
    model: str
    key_masked: str = ""


AiProviderItem = ApiResponse[AiProviderOut]


class NotifyScheduleOut(BaseModel):
    overdue_at: str
    review_reminder_at: str


class NotifyScheduleIn(BaseModel):
    overdue_at: str = Field(pattern=HHMM_PATTERN)
    review_reminder_at: str = Field(pattern=HHMM_PATTERN)


NotifyScheduleItem = ApiResponse[NotifyScheduleOut]