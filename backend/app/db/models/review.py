"""复盘成长（Review 上下文，M3-A）+ 周报提交/批注（M4b-A 数据层）。

三张表：
- reviews：一表三档（daily / weekly / monthly），四栏存 sections(JSON)、成稿存 content；
  `visibility='private'` 正文仅作者可读（SECURITY §三 / 权限矩阵条件①）。
  M4b 扩状态机 draft→final→submitted→reviewed（AI助手与数据管理 §5.2），
  `submitted_at` 记录提交时刻（状态迁移钩子判据）。
- ranking_snapshot：评分卡快照（**计算产物**：不进 change_log、可重算，D-26）。
- report_comments：周报批注（§三.3）；不进 sync、不写 change_log（D-28 同口径）。

契约见 docs/30-PRODUCT/知识库与度量.md §三.1 / §三.5 / §七；
M4b 增量见 docs/30-PRODUCT/AI助手与数据管理.md §三.3 / §5.2。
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
# M4b：final→submitted→reviewed 为单向流转（§5.2）；写入口径仍以 service 层校验为准
REVIEW_STATUSES = ("draft", "final", "submitted", "reviewed")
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
    )  # draft / final（单向，D-27）；M4b 扩 submitted / reviewed（§5.2）
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'"), nullable=False
    )  # manual / auto（月报惰性预生成，D-23）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    # M4b-A：提交时刻（final→submitted 时写入；撤回/驳回清空）。
    # 不继承 TimestampMixin 的 created/updated 语义：提交是业务事件，与行更新时刻解耦
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class ReportComment(Base, Baseline):
    """周报批注（AI助手与数据管理 §三.3，M4b 数据层）。

    评论者（leader/boss/admin）对他人 submitted 周报的讨论；正文私密性跟随
    review 的 visibility（team 才可被组内读）。不进 sync、不写 change_log（D-28）。
    """

    __tablename__ = "report_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)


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