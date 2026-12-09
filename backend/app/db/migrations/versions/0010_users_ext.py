"""0010：users.ext 个人偏好列（M4b-E，AI助手与数据管理 §七）。

个人中心偏好（默认首屏 / 卡片排序 / 提醒时间）写 `users.ext` JSON——
刻意不复用全局 `app_settings`：那是单机 KV 语义，多人登录后会把「我的偏好」
变成「大家的偏好」（§七 口径）。

幂等纪律与 0006 一致：
1) 旧库（已到 0009）：本支补一列；
2) 全新空库：0001 走 create_all（当前 models），升到 0010 时列已由 metadata
   建出——用 has_column 守卫跳过。
离线渲染（alembic upgrade --sql）无法 inspect，按「旧库缺列」无条件出 DDL。

降级用原生 DROP COLUMN（SQLite ≥ 3.35）：users ↔ groups 存在 FK 环（TD-22），
batch 重建 users 会踩 DROP 顺序问题（0006 同口径）。

Revision ID: 0010_users_ext
Revises: 0009_assistant_domain
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0010_users_ext"
down_revision = "0009_assistant_domain"
branch_labels = None
depends_on = None


def _has_ext_column(bind: sa.engine.Connection) -> bool:
    columns = sa.inspect(bind).get_columns("users")
    return any(col["name"] == "ext" for col in columns)


def upgrade() -> None:
    if context.is_offline_mode():
        op.add_column("users", sa.Column("ext", sa.JSON(), nullable=True))
        return
    bind = op.get_bind()
    if not _has_ext_column(bind):
        op.add_column("users", sa.Column("ext", sa.JSON(), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_column("users", "ext")
        return
    bind = op.get_bind()
    if _has_ext_column(bind):
        op.drop_column("users", "ext")