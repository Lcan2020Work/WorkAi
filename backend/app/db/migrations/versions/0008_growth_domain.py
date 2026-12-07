"""0008：复盘与知识域七表（reviews / documents / document_versions / document_stats
/ experience / ranking_snapshot / app_settings）。

M3-A 数据层（知识库与度量 §三）。server_default 与 models 逐项对齐。

两条路径都必须幂等（与 0007 同口径）：
1) 旧库（已到 0007）：本支补七表；
2) 全新空库：0001 走 create_all（当前 models），升到 0008 时七张模型表已由 metadata
   建出——用 has_table 守卫跳过。

派生/配置表纪律（D-20 同口径）：
- document_versions：不可变快照，不进 change_log（由 documents 留痕）；
- document_stats / ranking_snapshot：派生数据，不进 change_log、不进同步协议、可重算；
- app_settings：全局 KV 配置，不进 change_log（M4 多端时再评估）。

离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺结构」无条件出 DDL
（与 0005/0006/0007 的离线口径一致：生产库预览场景恒缺）。

Revision ID: 0008_growth_domain
Revises: 0007_info_domain
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0008_growth_domain"
down_revision = "0007_info_domain"
branch_labels = None
depends_on = None

# 时间戳 / 版本兜底列（base.py 的 TS_DEFAULT 与 VersionMixin 口径）
_TS = sa.text("CURRENT_TIMESTAMP")


def _create_reviews() -> None:
    op.create_table(
        "reviews",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'daily'")),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("sections", sa.JSON(), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("visibility", sa.String(10), nullable=False, server_default=sa.text("'private'")),
        sa.Column("status", sa.String(10), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_reviews_owner_id", "reviews", ["owner_id"])
    op.create_index("ix_reviews_client_uuid", "reviews", ["client_uuid"])
    # 一周期一篇：只约束未软删行（软删后可重写同周期）
    op.create_index(
        "uq_review_owner_kind_period",
        "reviews",
        ["owner_id", "kind", "period_start"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def _create_documents() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=sa.text("''")),
        # 分类树自引用：删父节点不删子树正文（子节点浮根）
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("tags", sa.String(200), nullable=True),
        sa.Column("share_token", sa.String(64), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"])
    op.create_index("ix_documents_parent_id", "documents", ["parent_id"])
    # 分享 token 全局唯一（只约束未软删 + 已发布行）
    op.create_index(
        "uq_document_share_token",
        "documents",
        ["share_token"],
        unique=True,
        sqlite_where=sa.text("share_token IS NOT NULL AND deleted_at IS NULL"),
        postgresql_where=sa.text("share_token IS NOT NULL AND deleted_at IS NULL"),
    )


def _create_document_versions() -> None:
    op.create_table(
        "document_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.UniqueConstraint("document_id", "version_no", name="uq_document_version_no"),
    )
    op.create_index("ix_document_versions_owner_id", "document_versions", ["owner_id"])


def _create_document_stats() -> None:
    op.create_table(
        "document_stats",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("visitor_hash", sa.String(64), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False, server_default=_TS),
    )
    op.create_index("ix_document_stats_document_id", "document_stats", ["document_id"])
    op.create_index("ix_document_stats_owner_id", "document_stats", ["owner_id"])
    op.create_index(
        "ix_document_stats_owner_kind_time", "document_stats", ["owner_id", "kind", "occurred_at"]
    )
    op.create_index(
        "ix_document_stats_doc_kind_time", "document_stats", ["document_id", "kind", "occurred_at"]
    )


def _create_experience() -> None:
    op.create_table(
        "experience",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'pitfall'")),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("tags", sa.String(200), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("source_ref", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'active'")),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_experience_owner_id", "experience", ["owner_id"])
    op.create_index("ix_experience_client_uuid", "experience", ["client_uuid"])
    op.create_index("ix_experience_owner_kind", "experience", ["owner_id", "kind", "updated_at"])


def _create_ranking_snapshot() -> None:
    op.create_table(
        "ranking_snapshot",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("period", sa.String(10), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("scores", sa.JSON(), nullable=True),
        sa.Column("weights", sa.JSON(), nullable=True),
        sa.Column("total", sa.Float(), nullable=False, server_default=sa.text("0")),
        sa.Column("computed_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.UniqueConstraint("owner_id", "period", "period_start", name="uq_ranking_owner_period_start"),
    )
    op.create_index("ix_ranking_snapshot_owner_id", "ranking_snapshot", ["owner_id"])
    op.create_index("ix_ranking_owner_computed", "ranking_snapshot", ["owner_id", "computed_at"])


def _create_app_settings() -> None:
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
    )


# 建表顺序：documents 必须先于 document_versions / document_stats（FK 目标）
_TABLES = (
    ("reviews", _create_reviews),
    ("documents", _create_documents),
    ("document_versions", _create_document_versions),
    ("document_stats", _create_document_stats),
    ("experience", _create_experience),
    ("ranking_snapshot", _create_ranking_snapshot),
    ("app_settings", _create_app_settings),
)

# 降级顺序：反依赖序（先删引用方）
_DROP_ORDER = (
    "app_settings",
    "ranking_snapshot",
    "experience",
    "document_stats",
    "document_versions",
    "documents",
    "reviews",
)


def upgrade() -> None:
    if context.is_offline_mode():
        for _, creator in _TABLES:
            creator()
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name, creator in _TABLES:
        if not inspector.has_table(name):
            creator()


def downgrade() -> None:
    if context.is_offline_mode():
        for name in _DROP_ORDER:
            op.drop_table(name)
        return
    inspector = sa.inspect(op.get_bind())
    for name in _DROP_ORDER:
        if inspector.has_table(name):
            # 索引随表删除，无需逐个 drop_index
            op.drop_table(name)