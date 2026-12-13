"""TD-26：回填历史 done 任务的 completed_at（0002 桥接遗留的 NULL）。

背景：0002 只在旧行 end_time 非空时才写 completed_at，靠模板/手工标 done 的旧行
留下了 done + NULL。运行期 task_repo.create/patch 已维护该字段，不会再产生新脏行，
所以这里一次性回填即可，不改 log_bridge。

口径（工作中心 §四.1 D-2）：completed_at = COALESCE(completed_at, updated_at)，
回填即把 updated_at 固化进 completed_at。目标行**不加 deleted_at 过滤**——
墓碑行的完成时间同样是统计口径的一部分。

三个刻意的取舍：
1. 纯 SQL（无 Python 循环）：0002 是纯数据迁移、0003 的数据段与索引 DDL 在
   离线 --sql 下同样整段跳过（读行 / get_indexes 无法渲染）；本迁移坚持静态
   SQL，使 `alembic upgrade ...:... --sql` 预览能完整呈现回填 DML
   （生产库迁移前备份与预览规范）。
2. 补记 change_log + version+1：ADR-004「change_log 是唯一事实流」，
   0002 搬数据时也逐行记了流水；只 UPDATE 不记账会让增量同步端漏掉这次变更。
3. 审计表 _migration_0004_backfill 存回填快照，downgrade 只还原「后来没再动过」的行
   （completed_at 仍等于回填值），用户之后重新完成的时间不能被抹掉；
   审计表随 downgrade 删除（test_clean_db_chain_is_repeatable 断言不留残表）。

Revision ID: 0004_backfill_completed_at
Revises: 0003_project_name_unique
"""

import sqlalchemy as sa
from alembic import op

from app.db.models.base import now_utc

revision = "0004_backfill_completed_at"
down_revision = "0003_project_name_unique"
branch_labels = None
depends_on = None

AUDIT_TABLE = "_migration_0004_backfill"
BACKFILL_DEVICE = "migration-0004"
# 与 D-2 的 COALESCE 兜底口径逐字一致：done 且 completed_at 为空
TARGET = "status = 'done' AND completed_at IS NULL"


def upgrade() -> None:
    # IF NOT EXISTS 而非 op.create_table：test_0003 用例会把版本号拨回 0002 再升，
    # 审计表可能已经在库里（0001 的 create_all 不认识它，也不会删它）
    op.execute(
        sa.text(
            f"CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} ("
            " task_id INTEGER PRIMARY KEY, filled_completed_at TIMESTAMP NOT NULL)"
        )
    )
    # OR IGNORE：重跑时不覆盖首次回填的快照（downgrade 的比对依据）
    op.execute(
        sa.text(
            f"INSERT OR IGNORE INTO {AUDIT_TABLE} (task_id, filled_completed_at)"
            f" SELECT id, updated_at FROM tasks WHERE {TARGET}"
        )
    )
    # 先记账后 UPDATE：此刻 TARGET 还能选中这批行。patch 里的时间转 ISO 'T' 分隔，
    # 与 json_dumps(datetime.isoformat()) 的格式一致。不用 strftime——'%H:%M:%S'
    # 里的 :M/:S 会被 sa.text() 误认成绑定参数。
    op.execute(
        sa.text(
            "INSERT INTO change_log (entity_type, entity_id, op, owner_id, actor_id,"
            " patch, version_after, device_id, ts)"
            " SELECT 'task', CAST(id AS TEXT), 'update', owner_id, owner_id,"
            " '{\"completed_at\":\"' || replace(CAST(updated_at AS TEXT), ' ', 'T') || '\"}',"
            f" version + 1, '{BACKFILL_DEVICE}', :ts"
            f" FROM tasks WHERE {TARGET}"
        ).bindparams(ts=now_utc())
    )
    # raw SQL 不触发 ORM onupdate → updated_at 保持不变，正是 downgrade 的比对依据
    op.execute(sa.text(f"UPDATE tasks SET completed_at = updated_at, version = version + 1 WHERE {TARGET}"))


def downgrade() -> None:
    # 只还原「回填后没再动过」的行：completed_at 仍等于快照值才置回 NULL
    op.execute(
        sa.text(
            "UPDATE tasks SET completed_at = NULL, version = version - 1"
            f" WHERE id IN (SELECT b.task_id FROM {AUDIT_TABLE} b JOIN tasks t ON t.id = b.task_id"
            " WHERE t.completed_at = b.filled_completed_at)"
        )
    )
    op.execute(sa.text(f"DELETE FROM change_log WHERE device_id = '{BACKFILL_DEVICE}'"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {AUDIT_TABLE}"))
