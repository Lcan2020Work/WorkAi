"""复盘成长（Review 上下文，M3-A）。

两张表：
- reviews：一表三档（daily / weekly / monthly），四栏存 sections(JSON)、成稿存 content；
  `visibility='private'` 正文仅作者可读（SECURITY §三 / 权限矩阵条件①）。
- ranking_snapshot：评分卡快照（**计算产物**：不进 change_log、可重算，D-26）。

契约见 docs/30-PRODUCT/知识库与度量.md §三.1 / §三.5 / §七。
"""

from datetime import date, datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline, now_utc

REVIEW_KINDS = ("daily", "weekly", "monthly")
REVIEW_STATUSES = ("draft", "final")
REVIEW_VISIBILITIES = ("private", "team")
REVIEW_SOURCES = ("manual", "auto")
RANKING_PERIODS = ("week", "month")

# 四栏骨架键（sections JSON 的唯一口径，前端与生成服务共用）
REVIEW_SECTION_KEYS = ("done_right", "improve", "tomorrow", "one_line")


class Review(Base, Baseline):
    __tablename__ = "reviews"
    __table_args__ = (
        # 一周期一篇：未软删行唯一；软删后可重写同周期（与 file_roots 部分索引同口径）
        Index(
            "uq_review_owner_kind_period",
            "owner_id",
            "kind",
            "period_start",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # kind 创建后不可改（换档 = 新建，同 D-22 纪律）
    kind: Mapped[str] = mapped_column(
        String(16), default="daily", server_default=text("'daily'"), nullable=False
    )
    # 业务日期存本地日历日，不做时区换算（base.py 口径）；period_end 含端点
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    sections: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 四栏，见 REVIEW_SECTION_KEYS
    content: Mapped[Optional[str]] = mapped_column(Text)  # Markdown 成稿（草稿可空；final 时非空）
    visibility: Mapped[str] = mapped_column(
        String(10), default="private", server_default=text("'private'"), nullable=False
    )  # private / team（M3 只写 private 语义）
    status: Mapped[str] = mapped_column(
        String(10), default="draft", server_default=text("'draft'"), nullable=False
    )  # draft / final（单向，D-27）
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'"), nullable=False
    )  # manual / auto（月报惰性预生成，D-23）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)


class RankingSnapshot(Base):
    """评分卡快照（D-26）：派生计算产物，刻意不继承 Baseline、不进 change_log。

    scores/weights 存 JSON 快照：权重改动可追溯（历史分不随配置漂移）。
    """

    __tablename__ = "ranking_snapshot"
    __table_args__ = (
        UniqueConstraint("owner_id", "period", "period_start", name="uq_ranking_owner_period_start"),
        Index("ix_ranking_owner_computed", "owner_id", "computed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    period: Mapped[str] = mapped_column(String(10), nullable=False)  # week / month
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    scores: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 各分项 0-100 归一化分
    weights: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 权重快照
    total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default=text("0"))
    computed_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=text("CURRENT_TIMESTAMP")
    )