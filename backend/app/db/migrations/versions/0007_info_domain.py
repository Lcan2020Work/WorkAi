"""0007：信息域五表（captures / materials / file_roots / file_nodes / events）+ FTS5 索引表。

M2-A 数据层（信息管理 §三、LOCAL-BRIDGE §四）。server_default 与 models 逐项对齐。

两条路径都必须幂等（与 0006 同口径）：
1) 旧库（已到 0006）：本支补五表 + 虚拟表；
2) 全新空库：0001 走 create_all（当前 models），升到 0007 时五张模型表已由 metadata
   建出——用 has_table 守卫跳过。**search_index 不属 SQLAlchemy 管理**，create_all
   不会建它，因此无论哪条路径都由本迁移以 raw SQL 创建（同样带守卫防重跑）。

搜索索引的写入钩子在 M2-D 落地（信息管理 §六）：本迁移只建表；
上线时用 `POST /search/reindex` 从存量数据回灌（幂等）。
`file_nodes` / `search_index` 是派生数据：不进 change_log、不进同步协议（D-20）。

离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺结构」无条件出 DDL
（与 0005/0006 的离线口径一致：生产库预览场景恒缺）。

Revision ID: 0007_info_domain
Revises: 0006_login_refresh_tokens
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0007_info_domain"
down_revision = "0006_login_refresh_tokens"
branch_labels = None
depends_on = None

# 时间戳 / 版本兜底列（base.py 的 TS_DEFAULT 与 VersionMixin 口径）
_TS = sa.text("CURRENT_TIMESTAMP")

SEARCH_INDEX_DDL = (
    "CREATE VIRTUAL TABLE search_index USING fts5("
    " entity UNINDEXED, entity_id UNINDEXED, owner_id UNINDEXED,"
    " title, body, tokenize = 'unicode61'"
    ")"
)


def _create_captures() -> None:
    op.create_table(
        "captures",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'text'")),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("url", sa.String(500), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("filed_as", sa.String(16), nullable=True),
        sa.Column("filed_ref", sa.String(64), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_captures_owner_id", "captures", ["owner_id"])
    op.create_index("ix_captures_owner_status", "captures", ["owner_id", "status", "created_at"])
    op.create_index("ix_captures_client_uuid", "captures", ["client_uuid"])


def _create_materials() -> None:
    op.create_table(
        "materials",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'note'")),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("url", sa.String(1000), nullable=True),
        sa.Column(
            "file_root_id",
            sa.Integer(),
            sa.ForeignKey("file_roots.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rel_path", sa.String(1000), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("tags", sa.String(200), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'inbox'")),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_materials_owner_id", "materials", ["owner_id"])
    op.create_index("ix_materials_file_root_id", "materials", ["file_root_id"])
    op.create_index("ix_materials_owner_status", "materials", ["owner_id", "status", "updated_at"])
    op.create_index("ix_materials_client_uuid", "materials", ["client_uuid"])


def _create_file_roots() -> None:
    op.create_table(
        "file_roots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("realpath", sa.String(500), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'active'")),
        sa.Column("last_scan_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_file_roots_owner_id", "file_roots", ["owner_id"])
    # 部分唯一索引：只约束未软删的行（软删后可重登同名路径，与 0003 同口径）
    op.create_index(
        "uq_file_root_owner_path",
        "file_roots",
        ["owner_id", "path"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def _create_file_nodes() -> None:
    # 刻意不带 Baseline 列（D-20 派生数据）：没有版本/软删/同步语义
    op.create_table(
        "file_nodes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "root_id",
            sa.Integer(),
            sa.ForeignKey("file_roots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rel_path", sa.String(1000), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("is_dir", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("mtime", sa.DateTime(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.UniqueConstraint("root_id", "rel_path", name="uq_file_node_root_path"),
    )
    op.create_index("ix_file_nodes_owner_id", "file_nodes", ["owner_id"])
    op.create_index("ix_file_nodes_owner_name", "file_nodes", ["owner_id", "name"])


def _create_events() -> None:
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("start_at", sa.DateTime(), nullable=False),
        sa.Column("end_at", sa.DateTime(), nullable=True),
        sa.Column("all_day", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("location", sa.String(200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'planned'")),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_events_owner_id", "events", ["owner_id"])
    op.create_index("ix_events_task_id", "events", ["task_id"])
    op.create_index("ix_events_owner_start", "events", ["owner_id", "start_at"])
    op.create_index("ix_events_client_uuid", "events", ["client_uuid"])


# 建表顺序：file_roots 必须先于 materials / file_nodes（FK 目标）
_TABLES = (
    ("captures", _create_captures),
    ("file_roots", _create_file_roots),
    ("file_nodes", _create_file_nodes),
    ("materials", _create_materials),
    ("events", _create_events),
)

# 降级顺序：反依赖序（先删引用方）
_DROP_ORDER = ("events", "materials", "file_nodes", "file_roots", "captures")


def upgrade() -> None:
    if context.is_offline_mode():
        for _, creator in _TABLES:
            creator()
        op.execute(SEARCH_INDEX_DDL)
        op.add_column("projects", sa.Column("client_uuid", sa.String(36), nullable=True))
        op.create_index("ix_projects_client_uuid", "projects", ["client_uuid"])
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name, creator in _TABLES:
        if not inspector.has_table(name):
            creator()
    # FTS5 虚拟表不属 metadata：create_all 不会建，任何路径都由本支建（守卫防重跑）
    if not inspector.has_table("search_index"):
        op.execute(SEARCH_INDEX_DDL)
    # projects 补 client_uuid（M2-A 项目写接口接入 sync 的回映射键）
    columns = {c["name"] for c in inspector.get_columns("projects")}
    if "client_uuid" not in columns:
        op.add_column("projects", sa.Column("client_uuid", sa.String(36), nullable=True))
    indexes = {ix["name"] for ix in inspector.get_indexes("projects")}
    if "ix_projects_client_uuid" not in indexes:
        op.create_index("ix_projects_client_uuid", "projects", ["client_uuid"])


def downgrade() -> None:
    if context.is_offline_mode():
        op.execute("DROP TABLE IF EXISTS search_index")
        for name in _DROP_ORDER:
            op.drop_table(name)
        op.drop_index("ix_projects_client_uuid", table_name="projects")
        op.drop_column("projects", "client_uuid")
        return
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("search_index"):
        op.execute("DROP TABLE IF EXISTS search_index")
    for name in _DROP_ORDER:
        if inspector.has_table(name):
            # 索引随表删除，无需逐个 drop_index
            op.drop_table(name)
    columns = {c["name"] for c in inspector.get_columns("projects")}
    if "client_uuid" in columns:
        # 先删依赖索引，否则 SQLite 原生 DROP COLUMN 报错（与 0006 同口径）
        op.drop_index("ix_projects_client_uuid", table_name="projects")
        op.drop_column("projects", "client_uuid")