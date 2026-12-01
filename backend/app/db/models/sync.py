"""变更流与同步基础设施（ADR-004 / 修复技术债 D1、D2）。

change_log 是「唯一事实流」：任何实体写入都在同一事务内追加一行，游标即自增 id。
  - push：客户端带 client_op_id（幂等）+ base_version（乐观锁）+ client_uuid（离线新建映射）
  - pull：客户端按 since 游标增量拉取
版本不符 → 409 且写 sync_conflicts，**永不静默丢弃**（旧实现丢数据的根治）。
"""
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, TS_DEFAULT, now_utc


class ChangeLog(Base):
    __tablename__ = "change_log"
    __table_args__ = (
        Index("ix_change_log_entity", "entity_type", "entity_id"),
        Index("ix_change_log_owner", "owner_id", "id"),
        UniqueConstraint("client_op_id", name="uq_change_log_client_op"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # 同步游标
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    op: Mapped[str] = mapped_column(String(16), nullable=False)  # create/update/delete/restore
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    actor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    patch: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 删除只存摘要，不存正文
    version_after: Mapped[Optional[int]] = mapped_column(Integer)
    device_id: Mapped[Optional[str]] = mapped_column(String(64))
    client_op_id: Mapped[Optional[str]] = mapped_column(String(36))  # NULL 之间互不冲突
    ts: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=TS_DEFAULT, index=True
    )


class SyncConflict(Base, TimestampMixin):
    """冲突留存：由用户在「数据管理」页选择 保留本地 / 采用服务器 / 合并。"""

    __tablename__ = "sync_conflicts"
    __table_args__ = (Index("ix_conflicts_owner_open", "owner_id", "resolved_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # 归属人：多人后冲突必须按 owner 隔离，否则 A 会看到 B 的冲突
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    device_id: Mapped[Optional[str]] = mapped_column(String(64))
    client_op_id: Mapped[Optional[str]] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(
        String(32), default="version_mismatch", server_default=text("'version_mismatch'")
    )
    base_version: Mapped[Optional[int]] = mapped_column(Integer)
    local_patch: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)
    server_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)
    resolution: Mapped[Optional[str]] = mapped_column(String(16))  # local/remote/merged/discarded
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class SyncDevice(Base, TimestampMixin):
    __tablename__ = "sync_devices"
    __table_args__ = (UniqueConstraint("device_key", name="uq_sync_device_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(80))
    platform: Mapped[Optional[str]] = mapped_column(String(24))  # web/electron/android/server
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    last_cursor: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    last_pushed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Notification(Base, TimestampMixin):
    """提醒中心：规则引擎 notify 动作的真实落点（修复旧实现 notify 空转）。"""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notify_user_read", "user_id", "read_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    level: Mapped[str] = mapped_column(
        String(12), default="info", server_default=text("'info'")
    )  # info/warn/success
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[Optional[str]] = mapped_column(Text)
    source_type: Mapped[Optional[str]] = mapped_column(String(32))
    source_id: Mapped[Optional[str]] = mapped_column(String(64))
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
