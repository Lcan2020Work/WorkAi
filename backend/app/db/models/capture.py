"""灵感/收件箱（Capture 上下文，M2-A）。

「灵感先收、事后再理」的落点：文本/链接两类快速录入，单向流转到任务或资料。
契约见 docs/30-PRODUCT/信息管理.md §三.1：
- kind 创建后不可改（换类型 = 丢弃重记）；
- status 单向 pending → filed | discarded（D-18，不可回退——防止一条灵感被转两次任务）。
"""

from typing import Optional

from sqlalchemy import Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline

CAPTURE_KINDS = ("text", "link")
CAPTURE_STATUSES = ("pending", "filed", "discarded")
# 转出目标：任务或资料（filed_as 只在这两种时非空）
CAPTURE_FILED_AS = ("task", "material")


class Capture(Base, Baseline):
    __tablename__ = "captures"
    __table_args__ = (
        # 收件箱主查询：owner + status 过滤、created_at 倒序（信息管理 §三.1 末行）
        Index("ix_captures_owner_status", "owner_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(
        String(16), default="text", server_default=text("'text'"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[Optional[str]] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default=text("'pending'"), nullable=False
    )
    filed_as: Mapped[Optional[str]] = mapped_column(String(16))
    # 转出实体的 id 或 client_uuid：id 便于直接跳转，uuid 兼容离线转出（当前动作离线置灰，只用 id）
    filed_ref: Mapped[Optional[str]] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'")
    )  # manual / hotkey / quickcard
    # 前端本地 id（离线新建 → push 回来时按它回映射，与 Task.client_uuid 同口径）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)