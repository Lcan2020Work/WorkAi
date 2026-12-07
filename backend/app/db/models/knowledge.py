"""知识/文件（Knowledge 上下文，M2-A）。

三张表：
- materials：资料库（链接/文件/笔记三类登记，收件箱→归档两态）；
- file_roots：本地工作区白名单（用户显式登记的根目录，D-14/D-15）；
- file_nodes：文件名索引（**派生数据**：不进 change_log、不进同步协议、可重建，D-20）。

契约见 docs/30-PRODUCT/信息管理.md §三.2 与 docs/10-ARCHITECTURE/LOCAL-BRIDGE.md §四/§七。
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline, now_utc

MATERIAL_KINDS = ("link", "file", "note")
MATERIAL_STATUSES = ("inbox", "active", "archived")


class Material(Base, Baseline):
    __tablename__ = "materials"
    __table_args__ = (
        Index("ix_materials_owner_status", "owner_id", "status", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # kind 创建后不可改（D-22）：三类字段语义不同（url / rel_path / body），允许互改等于允许脏行
    kind: Mapped[str] = mapped_column(
        String(16), default="note", server_default=text("'note'"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[Optional[str]] = mapped_column(String(1000))
    # 文件只引用不复制（需求 5 原文）：root + rel_path 是引用，打开时由前端拼绝对路径交文件桥
    file_root_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("file_roots.id", ondelete="SET NULL"), index=True
    )
    rel_path: Mapped[Optional[str]] = mapped_column(String(1000))
    body: Mapped[Optional[str]] = mapped_column(Text)
    tags: Mapped[Optional[str]] = mapped_column(String(200))  # 逗号分隔，沿用 legacy 口径（TD-36）
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'")
    )  # manual / capture
    status: Mapped[str] = mapped_column(
        String(16), default="inbox", server_default=text("'inbox'"), nullable=False
    )
    # 前端本地 id（离线新建 → push 回来时按它回映射，与 Task.client_uuid 同口径）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)


class FileRoot(Base, Baseline):
    """本地工作区白名单（LOCAL-BRIDGE §四）。

    执行层真源在主进程（D-15）：本表是跨端可见的副本，用于 Web 形态展示与将来多端同步。
    登记/移除走事务性两段写（主进程副本成功 + 本表成功），失败回滚主进程副本。
    """

    __tablename__ = "file_roots"
    __table_args__ = (
        # 同一用户名下「活跃根路径」只能一条；软删后可重登（与 projects 部分索引同口径）。
        # 已知边界：owner_id 可空时 NULLS DISTINCT 不保护 NULL 行——单用户本地形态不会走到。
        Index(
            "uq_file_root_owner_path",
            "owner_id",
            "path",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    # 登记时解析后的真实路径（PathGuard 比对基准；根被改名/删除后与 path 不一致 → stale）
    realpath: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="active", server_default=text("'active'")
    )  # active / stale
    last_scan_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class FileNode(Base):
    """文件名索引（派生数据，D-20）。

    **刻意不继承 Baseline**：这是从文件系统重建的缓存，没有版本/软删/同步语义——
    与 time_entries 不桥接同一条纪律（DOMAIN-MODEL §一「不进 change_log」）。
    删除根时 CASCADE（索引是派生数据）；materials 对根是 SET NULL（资料是用户资产）。
    """

    __tablename__ = "file_nodes"
    __table_args__ = (
        UniqueConstraint("root_id", "rel_path", name="uq_file_node_root_path"),
        Index("ix_file_nodes_owner_name", "owner_id", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    root_id: Mapped[int] = mapped_column(
        ForeignKey("file_roots.id", ondelete="CASCADE"), nullable=False
    )
    rel_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_dir: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # BigInteger：>2GB 文件在 32 位 Integer 溢出（SQLite 底层是 64 位 INTEGER，PG 给 BIGINT）
    size: Mapped[Optional[int]] = mapped_column(BigInteger)
    mtime: Mapped[Optional[datetime]] = mapped_column(DateTime)
    indexed_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=text("CURRENT_TIMESTAMP")
    )