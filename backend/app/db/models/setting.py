"""单机 KV 配置（M3-A）。

`app_settings` 是全局键值配置（无 owner 语义）：M3 起承载排名权重与开关
（`ranking.weights` / `ranking.enabled`，知识库与度量 §3.6）。
配置语义 → **不继承 Baseline、不进 change_log、不进 sync**（M4 多端时再评估）。
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, now_utc


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Optional[Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=now_utc,
        onupdate=now_utc,
        server_default=text("CURRENT_TIMESTAMP"),
    )


def get_setting(key: str, default: Any = None) -> Any:
    """读配置（独立会话；调用方负责必要时缓存）。行不存在返回 default。"""
    from app.db.engine import session_scope

    with session_scope() as session:
        row = session.get(AppSetting, key)
        return row.value if row is not None else default


def put_setting(key: str, value: Any) -> None:
    """写配置（幂等 upsert，独立事务）。"""
    from app.db.engine import session_scope

    with session_scope() as session:
        row = session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value=value))
        else:
            row.value = value