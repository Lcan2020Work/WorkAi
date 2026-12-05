"""baseline: 工作台领域模型 v1（身份 / 执行 / 同步 / 提醒）

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-30

基线一次性建表用 create_all（等价显式 DDL 但免手写 26 张表）；
**后续 revision 必须写显式 op.create_table / op.add_column**。
"""

import os

from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import models

    models.Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # 这道闸门是事故换来的（2026-12-01）：有人在排错时顺手跑了一句
    # `alembic downgrade base`（本意只想看报错），这里就直接 `drop_all` 把全部模型表
    # 删了。`downgrade` 是不可逆的批量 DROP，不该能被一条“随手查一下”的命令触发。
    # 真要重建：显式设 ALLOW_DROP_ALL=1（或走 docs/DEPLOYMENT.md 的重建流程）。
    if os.getenv("ALLOW_DROP_ALL") != "1":
        raise RuntimeError(
            "0001_baseline.downgrade 会 drop_all，一次性删掉 tasks / projects / change_log "
            "等全部模型表。确认这是你要的（而不是误指向了别的库）后，"
            "设 ALLOW_DROP_ALL=1 再执行。单库只想重跑结构请改用 `alembic upgrade head`。"
        )
    from app.db import models

    models.Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
