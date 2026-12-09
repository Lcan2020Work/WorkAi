"""组长 / BOSS 看板 schema（M4b-C，AI助手与数据管理 §5.1）。

空态契约：`meta.note='no_group'`（组长无组可依 → 空列表，不退化成全员）。
刻意不复用 PageMeta：note 是看板专属的空态标记，不应污染通用分页信封。
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class InsightMemberOut(BaseModel):
    """每成员一行；数字口径全部复用 /overview 同一谓词（§5.1，不另立聚合 SQL）。"""

    user_id: int
    username: str
    display_name: str = ""
    role: str = "member"
    done_today: int = 0
    open_overdue: int = 0
    focus_min_today: int = 0
    last_activity_at: Optional[datetime] = None
    review_submitted_today: bool = False


class InsightMeta(BaseModel):
    note: Optional[str] = None


class InsightMembersOut(BaseModel):
    data: Optional[List[InsightMemberOut]] = None
    meta: Optional[InsightMeta] = None