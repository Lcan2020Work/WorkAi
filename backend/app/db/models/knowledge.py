"""知识/文件（Knowledge 上下文，M2-A 起；M3-A 扩知识库与素材）。

M2-A 三张表：
- materials：资料库（链接/文件/笔记三类登记，收件箱→归档两态）；
- file_roots：本地工作区白名单（用户显式登记的根目录，D-14/D-15）；
- file_nodes：文件名索引（**派生数据**：不进 change_log、不进同步协议、可重建，D-20）。

M3-A 四张表（知识库与度量 §三.2～§三.4）：
- documents：个人知识库主档（Markdown + 分类树 parent_id + 发布短链）；
- document_versions：不可变版本快照（每次保存落一版，回滚不删历史）；
- document_stats：阅览/下载/分享事件流（**派生数据**：不进 change_log）；
- experience：经验素材库（五类 + 标签，进 sync 与 FTS）。

TD-36（M5 清算）：三域的 `tags` 逗号串列已废弃，标签并轨到 `tags` 表 + 三张关联表
（material_tags / document_tags / experience_tags，与 work.TaskTag 同构）；
清洗与同步口径唯一实现在 app.shared.tags，实体上的 `tags` 属性改为只读 property。

契约见 docs/30-PRODUCT/信息管理.md §三.2 与 docs/10-ARCHITECTURE/LOCAL-BRIDGE.md §四/§七、
docs/30-PRODUCT/知识库与度量.md §三。
"""

from datetime import datetime
from typing import List, Optional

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base, Baseline, now_utc
# 标签表跨域共享（TD-36）：work.Tag 不反向依赖 knowledge，可安全直接导入
from app.db.models.work import Tag

MATERIAL_KINDS = ("link", "file", "note")
MATERIAL_STATUSES = ("inbox", "active", "archived")

DOCUMENT_STATUSES = ("draft", "published", "archived")
DOCUMENT_STAT_KINDS = ("view", "download", "share")

EXPERIENCE_KINDS = ("pitfall", "trick", "script", "template", "case")
EXPERIENCE_SOURCES = ("manual", "review", "material")
EXPERIENCE_STATUSES = ("active", "archived")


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
    # 标签并轨（TD-36）：原 tags 逗号串列已删，读写经关联表走 app.shared.tags
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'")
    )  # manual / capture
    status: Mapped[str] = mapped_column(
        String(16), default="inbox", server_default=text("'inbox'"), nullable=False
    )
    # 前端本地 id（离线新建 → push 回来时按它回映射，与 Task.client_uuid 同口径）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    material_tags: Mapped[List["MaterialTag"]] = relationship(
        back_populates="material", cascade="all, delete-orphan"
    )

    @property
    def tags(self) -> List[str]:
        return [link.tag.name for link in self.material_tags if link.tag is not None]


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


class Document(Base, Baseline):
    """知识库主档（知识库与度量 §3.2）。

    在线写（D-24：不进 sync，离线前端置灰）；发布后 `share_token` 非空即公开可读，
    撤销 = token 置空 + 回 draft（旧链立即 404）。
    """

    __tablename__ = "documents"
    __table_args__ = (
        # 分享 token 全局唯一（只约束未软删 + 已发布行）；NULL 不参与
        Index(
            "uq_document_share_token",
            "share_token",
            unique=True,
            sqlite_where=text("share_token IS NOT NULL AND deleted_at IS NULL"),
            postgresql_where=text("share_token IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))  # Markdown 源文
    # 分类树自引用；SET NULL：删父节点不删子树正文（子节点浮根）
    parent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), default="draft", server_default=text("'draft'"), nullable=False
    )  # draft / published / archived
    # 标签并轨（TD-36）：原 tags 逗号串列已删，读写经关联表走 app.shared.tags
    share_token: Mapped[Optional[str]] = mapped_column(String(64))  # token_urlsafe(16) → 22 字符
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    document_tags: Mapped[List["DocumentTag"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )

    @property
    def tags(self) -> List[str]:
        return [link.tag.name for link in self.document_tags if link.tag is not None]


class DocumentVersion(Base):
    """版本快照（不可变）：每次保存落一版；回滚 = 旧内容写回主档（再落一版）。

    刻意不继承 Baseline：没有软删/版本语义，不进 change_log（由 documents 留痕）。
    """

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="uq_document_version_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 起
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=text("CURRENT_TIMESTAMP")
    )


class DocumentStat(Base):
    """计数事件流（派生数据，知识库与度量 §3.3）。

    不进 change_log / 不进 sync / 可重算。visitor_hash = sha256(ip|yyyymmdd|盐)[:32]，
    不留 IP 明文；view 按「同 IP + 同文档 + 同日」去重，download/share 每次计数。
    """

    __tablename__ = "document_stats"
    __table_args__ = (
        Index("ix_document_stats_owner_kind_time", "owner_id", "kind", "occurred_at"),
        Index("ix_document_stats_doc_kind_time", "document_id", "kind", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 冗余 owner：个人计数卡与排名聚合免 join（文档软删后事件随主档留存语义不考虑——CASCADE 已删）
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # view / download / share
    visitor_hash: Mapped[Optional[str]] = mapped_column(String(64))  # 匿名侧去重键；share 为用户动作可空
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=text("CURRENT_TIMESTAMP")
    )


class Experience(Base, Baseline):
    """经验素材库（知识库与度量 §3.4）：五类 + 标签，进 sync（轻量条目）与 FTS。"""

    __tablename__ = "experience"
    __table_args__ = (Index("ix_experience_owner_kind", "owner_id", "kind", "updated_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # kind 创建后不可改（换类 = 新建 + 归档旧行，D-22 同口径）
    kind: Mapped[str] = mapped_column(
        String(16), default="pitfall", server_default=text("'pitfall'"), nullable=False
    )  # pitfall / trick / script / template / case
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # 标签并轨（TD-36）：原 tags 逗号串列已删，读写经关联表走 app.shared.tags
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'")
    )  # manual / review / material
    source_ref: Mapped[Optional[str]] = mapped_column(String(64))  # 来源实体服务端 id
    status: Mapped[str] = mapped_column(
        String(16), default="active", server_default=text("'active'"), nullable=False
    )
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    experience_tags: Mapped[List["ExperienceTag"]] = relationship(
        back_populates="experience", cascade="all, delete-orphan"
    )

    @property
    def tags(self) -> List[str]:
        return [link.tag.name for link in self.experience_tags if link.tag is not None]


# ── TD-36：标签关联表（与 work.TaskTag 同构；全量覆盖式同步见 app.shared.tags）──
class MaterialTag(Base):
    __tablename__ = "material_tags"

    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )

    material: Mapped["Material"] = relationship(back_populates="material_tags")
    tag: Mapped[Optional["Tag"]] = relationship()


class DocumentTag(Base):
    __tablename__ = "document_tags"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )

    document: Mapped["Document"] = relationship(back_populates="document_tags")
    tag: Mapped[Optional["Tag"]] = relationship()


class ExperienceTag(Base):
    __tablename__ = "experience_tags"

    experience_id: Mapped[int] = mapped_column(
        ForeignKey("experience.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )

    experience: Mapped["Experience"] = relationship(back_populates="experience_tags")
    tag: Mapped[Optional["Tag"]] = relationship()