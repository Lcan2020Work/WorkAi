"""日程（Schedule 上下文，M2-A）。

单条事件（无重复规则，TD-37），时间口径：
- start_at / end_at 一律 UTC naive（ADR-011），展示与区间换算走 clock.py；
- 「今日日程」= start_at ∈ 今日 OR 跨天事件（start_at < day_end AND (end_at IS NULL OR end_at > day_start)），
  半开区间 [day_start_utc, day_end_utc)，与 done_today 卡同一条纪律（TD-26 教训）。

契约见 docs/30-PRODUCT/信息管理.md §三.3。
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline

EVENT_STATUSES = ("planned", "done", "canceled")


class Event(Base, Baseline):
    __tablename__ = "events"
    __table_args__ = (
        # 日程主查询：owner + 时间轴倒序/区间过滤（信息管理 §三.3 末行）
        Index("ix_events_owner_start", "owner_id", "start_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    location: Mapped[Optional[str]] = mapped_column(String(200))
    note: Mapped[Optional[str]] = mapped_column(Text)
    # 与任务绑定（可空）：刻意不设 FK——任务软删/物理清理不影响事件行本身
    task_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(
        String(16), default="planned", server_default=text("'planned'"), nullable=False
    )
    # 前端本地 id（离线新建 → push 回来时按它回映射，与 Task.client_uuid 同口径）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)