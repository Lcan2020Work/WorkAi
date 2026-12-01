"""baseline: 工作台领域模型 v1（身份 / 执行 / 同步 / 提醒）

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-30

基线一次性建表用 create_all（等价显式 DDL 但免手写 26 张表）；
**后续 revision 必须写显式 op.create_table / op.add_column**。
"""
from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import models

    models.Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    from app.db import models

    models.Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
