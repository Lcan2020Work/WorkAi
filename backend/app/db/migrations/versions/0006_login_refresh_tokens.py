"""0006：refresh_tokens 表 + users 登录安全三列（M4a 第 0 步，权限矩阵 §八.3）。

登录体系（M4a Week1 起使用）需要：
- refresh_tokens：轮换式 refresh 令牌，服务端只存 sha256，登出/重放时撤销；
- users.must_change_password / failed_count / locked_until：首登强制改密、失败计数与锁定。

两条路径都必须幂等：
1) 旧库（已到 0005）：本支补表补列；
2) 全新空库：0001 走 create_all（当前 models），升到 0006 时表与列已由 metadata
   建出——用 has_table / has_column 守卫跳过，不撞 duplicate column。
离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺结构」无条件出 DDL
（与 0005 的离线口径一致：生产库预览场景恒缺）。

降级用原生 DROP COLUMN（SQLite ≥ 3.35；DEPLOYMENT 钉的 Python 3.12 自带 3.45+），
刻意不用 batch 重建——users ↔ groups 存在 FK 环（TD-22），重建 users 会踩
DROP 顺序问题，原生 DROP COLUMN 绕开整条重建链。

Revision ID: 0006_login_refresh_tokens
Revises: 0005_timer_utc_cleansing
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0006_login_refresh_tokens"
down_revision = "0005_timer_utc_cleansing"
branch_labels = None
depends_on = None

# (列名, 列定义)；server_default 与 models/auth.py 逐项对齐
_COLUMNS = (
    (
        "must_change_password",
        sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false()),
    ),
    (
        "failed_count",
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    ),
    ("locked_until", sa.Column("locked_until", sa.DateTime(), nullable=True)),
)


def _existing_user_columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("users")}


def _create_refresh_tokens() -> None:
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("device_name", sa.String(120), nullable=True),
        # TimestampMixin 口径（base.py 的 TS_DEFAULT）
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])


def upgrade() -> None:
    if context.is_offline_mode():
        _create_refresh_tokens()
        for _, column in _COLUMNS:
            op.add_column("users", column)
        return
    if not sa.inspect(op.get_bind()).has_table("refresh_tokens"):
        _create_refresh_tokens()
    existing = _existing_user_columns()
    for name, column in _COLUMNS:
        if name not in existing:
            op.add_column("users", column)


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
        op.drop_table("refresh_tokens")
        for name, _ in reversed(_COLUMNS):
            op.drop_column("users", name)
        return
    if sa.inspect(op.get_bind()).has_table("refresh_tokens"):
        op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
        op.drop_table("refresh_tokens")
    existing = _existing_user_columns()
    for name, _ in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("users", name)
