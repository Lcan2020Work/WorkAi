"""0011：日程重复规则（TD-37，信息管理 §三.3）。

两张表的变化：
1) 新表 `recurrences`：系列真源（freq/interval/byweekday/month_day/until_date + 模板字段）；
2) `events` 加两列：`recurrence_id`（普通事件为 NULL）+ `occurrence_date`（本地日历日），
   并建部分唯一索引 `uq_event_recurrence_occurrence`——同一系列同一天只允许一行，
   是物化生成器幂等的硬兜底（NULL 行不参与约束）。

幂等纪律与 0007/0010 一致：
1) 旧库（已到 0010）：本支建表/补列/补索引；
2) 全新空库：0001 走 create_all（当前 models），升到 0011 时对象已由 metadata
   建出——用 has_table / 列差 / 索引差守卫跳过。
离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺对象」无条件出 DDL。

降级用原生 DROP COLUMN（SQLite ≥ 3.35，0010 同口径）：先删两列各自的索引
（SQLite 不允许 DROP 被索引引用的列），再删列，最后删规则表。

Revision ID: 0011_schedule_recurrences
Revises: 0010_users_ext
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0011_schedule_recurrences"
down_revision = "0010_users_ext"
branch_labels = None
depends_on = None

_TS = sa.text("CURRENT_TIMESTAMP")

# events 两列（迁移与 0007 的 _create_events 同一套列风格）
_EVENT_COLUMNS = (
    sa.Column("recurrence_id", sa.Integer(), nullable=True),
    sa.Column("occurrence_date", sa.Date(), nullable=True),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def _has_index(index_name: str) -> bool:
    names = {ix["name"] for ix in sa.inspect(op.get_bind()).get_indexes("events")}
    return index_name in names


def _create_recurrences() -> None:
    op.create_table(
        "recurrences",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("freq", sa.String(16), nullable=False),
        sa.Column("interval", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("byweekday", sa.String(32), nullable=True),
        sa.Column("month_day", sa.Integer(), nullable=True),
        sa.Column("start_at", sa.DateTime(), nullable=False),
        sa.Column("end_at", sa.DateTime(), nullable=True),
        sa.Column("all_day", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("location", sa.String(200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("until_date", sa.Date(), nullable=True),
        sa.Column("last_materialized_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_recurrences_owner_id", "recurrences", ["owner_id"])
    op.create_index("ix_recurrences_task_id", "recurrences", ["task_id"])
    op.create_index("ix_recurrences_owner_until", "recurrences", ["owner_id", "until_date"])


def _create_event_occurrence_indexes() -> None:
    op.create_index("ix_events_recurrence_id", "events", ["recurrence_id"])
    # 部分唯一索引：只约束未软删的系列 occurrence（普通事件与已软删行不参与，
    # 改写系列时软删旧行后可重建同日期行）
    op.create_index(
        "uq_event_recurrence_occurrence",
        "events",
        ["recurrence_id", "occurrence_date"],
        unique=True,
        sqlite_where=sa.text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
        postgresql_where=sa.text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
    )


def upgrade() -> None:
    if context.is_offline_mode():
        _create_recurrences()
        for column in _EVENT_COLUMNS:
            op.add_column("events", column.copy())
        _create_event_occurrence_indexes()
        return
    if not _has_table("recurrences"):
        _create_recurrences()
    if not _has_column("events", "recurrence_id"):
        op.add_column("events", _EVENT_COLUMNS[0].copy())
    if not _has_column("events", "occurrence_date"):
        op.add_column("events", _EVENT_COLUMNS[1].copy())
    if not _has_index("ix_events_recurrence_id"):
        op.create_index("ix_events_recurrence_id", "events", ["recurrence_id"])
    if not _has_index("uq_event_recurrence_occurrence"):
        op.create_index(
            "uq_event_recurrence_occurrence",
            "events",
            ["recurrence_id", "occurrence_date"],
            unique=True,
            sqlite_where=sa.text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
            postgresql_where=sa.text("recurrence_id IS NOT NULL AND deleted_at IS NULL"),
        )


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_index("uq_event_recurrence_occurrence", table_name="events")
        op.drop_index("ix_events_recurrence_id", table_name="events")
        op.drop_column("events", "occurrence_date")
        op.drop_column("events", "recurrence_id")
        op.drop_table("recurrences")
        return
    if _has_index("uq_event_recurrence_occurrence"):
        op.drop_index("uq_event_recurrence_occurrence", table_name="events")
    if _has_index("ix_events_recurrence_id"):
        op.drop_index("ix_events_recurrence_id", table_name="events")
    if _has_column("events", "occurrence_date"):
        op.drop_column("events", "occurrence_date")
    if _has_column("events", "recurrence_id"):
        op.drop_column("events", "recurrence_id")
    if _has_table("recurrences"):
        op.drop_table("recurrences")