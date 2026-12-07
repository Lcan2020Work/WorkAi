"""提醒中心 schema（M2-D，TD-07）。"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    level: str = "info"
    title: str
    body: Optional[str] = None
    source_type: Optional[str] = None
    source_id: Optional[str] = None
    read_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class NotificationListOut(BaseModel):
    items: List[NotificationOut] = Field(default_factory=list)
    unread: int = 0