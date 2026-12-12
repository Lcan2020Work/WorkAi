"""0013：标签并轨（TD-36）——三域逗号串列 → tags 表 + 关联表。

对三张实体表（materials / documents / experience）做同一组操作：
1) 各建一张关联表（material_tags / document_tags / experience_tags）：
   复合主键 (实体 id, tag_id) + 双 FK CASCADE，与既有 task_tags 同构；
2) 存量回填：把旧 `tags` 逗号串拆成关联行——按行的 owner_id get-or-create
   `tags` 表记录（清洗口径与 app.shared.tags 一致：strip、截断 40、去重、上限 12）；
3) 删旧 `tags` 列（原生 DROP COLUMN；该列无索引引用，与 0010/0011 同口径）。

回填是存储形态治理、不是内容变更：**不记 change_log、不推 version**
（客户端下次写该行时自然拿到新形态；升级前入队的离线 op 由 schema 的
before-validator 兼容，渲染层兼容旧缓存，详见信息管理.md §十）。

幂等：建表/删列均有守卫；回填以「旧列存在」为前提——重跑时列已删，整体跳过。
downgrade 从关联表按 tag_id 顺序拼回逗号串（含逗号的标签名会被重拆，
属回退路径的已知取舍，尽力还原）。离线渲染（alembic upgrade --sql）只出 DDL、
跳过回填（--sql 无法读行）。

Revision ID: 0013_tag_unification
Revises: 0012_workflow_tasks_model
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0013_tag_unification"
down_revision = "0012_workflow_tasks_model"
branch_labels = None
depends_on = None

# (实体表, 关联表, 关联表中的本表 FK 列)
_TABLES = (
    ("materials", "material_tags", "material_id"),
    ("documents", "document_tags", "document_id"),
    ("experience", "experience_tags", "experience_id"),
)

TAG_MAX_LEN = 40
TAG_MAX_COUNT = 12


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def _create_links(table: str, link_table: str, fk: str) -> None:
    op.create_table(
        link_table,
        sa.Column(
            fk, sa.Integer(), sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "tag_id", sa.Integer(), sa.ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
        ),
    )


def _clean(raw) -> list:
    cleaned: list = []
    for part in str(raw or "").split(","):
        name = part.strip()[:TAG_MAX_LEN]
        if name and name not in cleaned:
            cleaned.append(name)
    return cleaned[:TAG_MAX_COUNT]


def _tag_id(bind, name: str, owner_id) -> int:
    """按 (name, owner) get-or-create tags 行（owner 比较 NULL 安全、跨库可移植）。"""
    if owner_id is None:
        stmt = sa.text("SELECT id FROM tags WHERE name = :name AND owner_id IS NULL")
        params = {"name": name}
    else:
        stmt = sa.text("SELECT id FROM tags WHERE name = :name AND owner_id = :owner")
        params = {"name": name, "owner": owner_id}
    row = bind.execute(stmt, params).first()
    if row is not None:
        return int(row[0])
    bind.execute(
        sa.text(
            "INSERT INTO tags (name, owner_id, created_at, updated_at)"
            " VALUES (:name, :owner, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ),
        {"name": name, "owner": owner_id},
    )
    return int(bind.execute(stmt, params).first()[0])


def _backfill(table: str, link_table: str, fk: str) -> None:
    """旧逗号串 → 关联行；旧列不存在（重跑）直接跳过。"""
    if context.is_offline_mode() or not _has_column(table, "tags"):
        return
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            f"SELECT id, owner_id, tags FROM {table}"
            " WHERE tags IS NOT NULL AND TRIM(tags) != ''"
        )
    ).fetchall()
    for row_id, owner_id, raw in rows:
        for name in _clean(raw):
            tag_id = _tag_id(bind, name, owner_id)
            exists = bind.execute(
                sa.text(f"SELECT 1 FROM {link_table} WHERE {fk} = :rid AND tag_id = :tid"),
                {"rid": row_id, "tid": tag_id},
            ).first()
            if exists is None:
                bind.execute(
                    sa.text(f"INSERT INTO {link_table} ({fk}, tag_id) VALUES (:rid, :tid)"),
                    {"rid": row_id, "tid": tag_id},
                )


def _restore_column(table: str, link_table: str, fk: str) -> None:
    """downgrade：重建 tags 列并从关联表拼回逗号串（按 tag_id 顺序）。"""
    op.add_column(table, sa.Column("tags", sa.String(200), nullable=True))
    bind = op.get_bind()
    rows = bind.execute(sa.text(f"SELECT id FROM {table}")).fetchall()
    for (row_id,) in rows:
        names = [
            r[0]
            for r in bind.execute(
                sa.text(
                    f"SELECT t.name FROM {link_table} l JOIN tags t ON t.id = l.tag_id"
                    f" WHERE l.{fk} = :rid ORDER BY l.tag_id"
                ),
                {"rid": row_id},
            ).fetchall()
        ]
        if names:
            bind.execute(
                sa.text(f"UPDATE {table} SET tags = :tags WHERE id = :rid"),
                {"tags": ",".join(names), "rid": row_id},
            )


def upgrade() -> None:
    if context.is_offline_mode():
        for table, link_table, fk in _TABLES:
            _create_links(table, link_table, fk)
        for table, _, _ in _TABLES:
            op.drop_column(table, "tags")
        return
    for table, link_table, fk in _TABLES:
        if not _has_table(link_table):
            _create_links(table, link_table, fk)
    for table, link_table, fk in _TABLES:
        _backfill(table, link_table, fk)
        if _has_column(table, "tags"):
            op.drop_column(table, "tags")


def downgrade() -> None:
    if context.is_offline_mode():
        for table, _, _ in _TABLES:
            op.add_column(table, sa.Column("tags", sa.String(200), nullable=True))
        for _, link_table, _ in _TABLES:
            op.drop_table(link_table)
        return
    for table, link_table, fk in _TABLES:
        if not _has_column(table, "tags"):
            _restore_column(table, link_table, fk)
        if _has_table(link_table):
            op.drop_table(link_table)