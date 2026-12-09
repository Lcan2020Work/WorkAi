"""0009：AI 助手域三表 + reviews 扩两列（M4b-A 数据层，AI助手与数据管理 §三）。

三张新表：
- conversations：对话（Baseline；软删会话的消息保留）；
- assistant_messages：消息 + 工具调用状态（仅 TimestampMixin；tool_call_id 唯一索引
  是 confirm/reject 的 CAS 定位键）；
- report_comments：周报批注（Baseline；随 reviews 物理 CASCADE）。

reviews 扩两列：`submitted_at` 物理新增；`status` 枚举扩为 draft|final|submitted|reviewed
走**应用层校验**（REVIEW_STATUSES 常量），不建 DB CHECK（§3.4）。

数据纪律（D-28）：三张新表不进 sync、不写 change_log。

两条路径都必须幂等（与 0008 同口径）：
1) 旧库（已到 0008）：本支补三表 + 一列；
2) 全新空库：0001 走 create_all（当前 models），升到 0009 时三张模型表与
   submitted_at 列已由 metadata 建出——用 has_table / 列检查守卫跳过。

离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺结构」无条件出 DDL
（与 0005～0008 的离线口径一致）。

Revision ID: 0009_assistant_domain
Revises: 0008_growth_domain
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0009_assistant_domain"
down_revision = "0008_growth_domain"
branch_labels = None
depends_on = None

# 时间戳兜底列（base.py 的 TS_DEFAULT 口径）
_TS = sa.text("CURRENT_TIMESTAMP")


def _create_conversations() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(200), nullable=False, server_default=sa.text("'新对话'")),
        sa.Column("last_message_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_conversations_owner_id", "conversations", ["owner_id"])
    # 列表排序键（updated_at 会被改名等操作扰动，故单列）
    op.create_index("ix_conversations_last_message_at", "conversations", ["last_message_at"])


def _create_assistant_messages() -> None:
    op.create_table(
        "assistant_messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "conversation_id",
            sa.Integer(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("source", sa.String(10), nullable=True),
        sa.Column("usage", sa.JSON(), nullable=True),
        sa.Column("refs", sa.JSON(), nullable=True),
        sa.Column("tool_call_id", sa.String(36), nullable=True),
        sa.Column("tool_name", sa.String(40), nullable=True),
        sa.Column("tool_args", sa.JSON(), nullable=True),
        sa.Column("tool_status", sa.String(16), nullable=True),
        sa.Column("tool_result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
    )
    op.create_index("ix_assistant_messages_conversation_id", "assistant_messages", ["conversation_id"])
    op.create_index("ix_assistant_messages_owner_id", "assistant_messages", ["owner_id"])
    # 唯一索引：confirm/reject 的定位键，同时防重复提议同一调用
    op.create_index(
        "ix_assistant_messages_tool_call_id", "assistant_messages", ["tool_call_id"], unique=True
    )


def _create_report_comments() -> None:
    op.create_table(
        "report_comments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "review_id",
            sa.Integer(),
            sa.ForeignKey("reviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=_TS),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ext", sa.JSON(), nullable=True),
    )
    op.create_index("ix_report_comments_review_id", "report_comments", ["review_id"])
    op.create_index("ix_report_comments_owner_id", "report_comments", ["owner_id"])


def _add_reviews_submitted_at() -> None:
    op.add_column("reviews", sa.Column("submitted_at", sa.DateTime(), nullable=True))


# 建表顺序：conversations 必须先于 assistant_messages（FK 目标）
_TABLES = (
    ("conversations", _create_conversations),
    ("assistant_messages", _create_assistant_messages),
    ("report_comments", _create_report_comments),
)

# 降级顺序：反依赖序（先删引用方）
_DROP_ORDER = ("assistant_messages", "report_comments", "conversations")


def _has_reviews_column(bind: sa.engine.Connection) -> bool:
    columns = sa.inspect(bind).get_columns("reviews")
    return any(col["name"] == "submitted_at" for col in columns)


def upgrade() -> None:
    if context.is_offline_mode():
        for _, creator in _TABLES:
            creator()
        _add_reviews_submitted_at()
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name, creator in _TABLES:
        if not inspector.has_table(name):
            creator()
    if not _has_reviews_column(bind):
        _add_reviews_submitted_at()


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_column("reviews", "submitted_at")
        for name in _DROP_ORDER:
            op.drop_table(name)
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _has_reviews_column(bind):
        # SQLite 老版本不支持 DROP COLUMN，走 batch 重建（0003 口径）
        with op.batch_alter_table("reviews") as batch_op:
            batch_op.drop_column("submitted_at")
    for name in _DROP_ORDER:
        if inspector.has_table(name):
            # 索引随表删除，无需逐个 drop_index
            op.drop_table(name)