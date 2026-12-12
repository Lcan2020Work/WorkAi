"""日程（Schedule 上下文，M2-A；TD-37 增重复规则）。

单条事件 + 重复规则两张表：
- start_at / end_at 一律 UTC naive（ADR-011），展示与区间换算走 clock.py；
- 「今日日程」= start_at ∈ 今日 OR 跨天事件（start_at < day_end AND (end_at IS NULL OR end_at > day_start)），
  半开区间 [day_start_utc, day_end_utc)，与 done_today 卡同一条纪律（TD-26 教训）；
- `recurrences` 是系列真源，物化展开为 events occurrence 行（TD-37）：
  occurrence 就是普通事件行（可单独改/取消/完成），`recurrence_id` + `occurrence_date`
  标注来源；不设 FK——规则软删不影响已生成行（与 task_id 同口径）；
- 部分唯一索引 (recurrence_id, occurrence_date) 防同一天重复生成（NULL 行不参与）。

契约见 docs/30-PRODUCT/信息管理.md §三.3。
"""

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, String, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline

EVENT_STATUSES = ("planned", "done", "canceled")
# 重复频率（TD-37 V1 三档；weekly 配 byweekday、monthly 配 month_day）
RECURRENCE_FREQS = ("daily", "weekly", "monthly")


class Event(Base, Baseline):
    __tablename__ = "events"
    __table_args__ = (
        # 日程主查询：owner + 时间轴倒序/区间过滤（信息管理 §三.3 末行）
        Index("ix_events_owner_start", "owner_id", "start_at"),
        # TD-37：同一系列同一天只允许一行 occurrence（生成器幂等的硬兜底；
        # 部分索引——普通事件与已软删行不参与约束，改写系列时可重建同日期行）
        Index(
            "uq_event_recurrence_occurrence",
            "recurrence_id",
            "occurrence_date",
            unique=True,
            sqlite_where=text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
            postgresql_where=text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
        ),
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
    # TD-37：所属系列（普通单条事件为 NULL）+ 该 occurrence 的本地日历日
    recurrence_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    occurrence_date: Mapped[Optional[date]] = mapped_column(Date)


class Recurrence(Base, Baseline):
    """重复规则（TD-37）：系列真源，物化展开为 `events` 行。

    语义（V1，信息管理 §三.3）：
    - freq = daily / weekly / monthly，interval = 每 N 个周期；weekly 的 byweekday
      是逗号分隔的 0-6（0=周一，与 date.weekday 同口径）；monthly 的 month_day
      是 1-31（短月取月末）；until_date 是规则终止日（含，本地日历日；NULL=无期限）；
    - start_at 的**本地时钟时刻**是每期的固定时刻（物化时按本地日平移后转回 UTC）；
    - 单条 occurrence 的修改/取消只作用于该行；改系列则重建未来 planned 行。
    """

    __tablename__ = "recurrences"
    __table_args__ = (Index("ix_recurrences_owner_until", "owner_id", "until_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    freq: Mapped[str] = mapped_column(String(16), nullable=False)
    interval: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)
    byweekday: Mapped[Optional[str]] = mapped_column(String(32))
    month_day: Mapped[Optional[int]] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    location: Mapped[Optional[str]] = mapped_column(String(200))
    note: Mapped[Optional[str]] = mapped_column(Text)
    task_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    until_date: Mapped[Optional[date]] = mapped_column(Date)
    # 滚动补齐的观察位（topup 作业昨日之前已覆盖到哪一天；诊断用，不参与判定）
    last_materialized_date: Mapped[Optional[date]] = mapped_column(Date)