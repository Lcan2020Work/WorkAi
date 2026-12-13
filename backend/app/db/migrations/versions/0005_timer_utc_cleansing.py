"""TD-29：把旧计时器/工作流写下的本地时间字符串清洗成 UTC。

背景：repository._now_str() 原来写本地时间（datetime.now()），三个落点：
log_entries.start_time/end_time（计时器）、workflow_rules.last_run_at（规则运行）。
0002 迁移把 start/end 当 naive UTC 搬进 tasks.started_at/ended_at，done 行再
completed_at=ended → 快 8 小时（UTC+8）。代码侧已同步修复（_now_str 切 UTC、
stop_timer 时长两端 UTC、桥接白名单补 started_at/ended_at）。

为什么 0 行也要有这支迁移（2026-12-02 实测生产库无脏行）：
代码修复后新写入是 UTC，旧本地串与新 UTC 串**无法再区分**——清洗窗口只在
修复落地前。现在跑是 no-op；将来还原旧备份重跑迁移链时本支自动兜住。
**运维约束：0005 与代码修复必须同进同退**——若只 downgrade 迁移而新代码
继续跑，新写的 UTC 行会在重升时被误当本地串再转一次。

口径与取舍：
1. 偏移量取 settings.local_timezone 在迁移时刻的 UTC 偏移（经 clock.local_tz，
   不硬编码 -8）。Asia/Shanghai 自 1991 年起固定 +8 无 DST，历史换算精确；
   DST 时区按当前偏移换算历史行可能有 ±1h 残差（登记取舍，与 TD-26 的
   DST 取舍同族；本库口径就是 Asia/Shanghai）。偏移恰为 0 的窗口（如
   LOCAL_TIMEZONE=UTC，或 DST 时区恰逢 0 偏移季）整支 no-op——审计表一张
   都不建，历史 +1h 脏行不被清洗；本库 Asia/Shanghai 恒定 +8 不触发。
2. 纯 SQL（无读行分支）：支持 `alembic upgrade 0004...:0005 --sql` 离线预览。
   旧表可能不存在（干净库由 repository.init_db 建）：在线用 has_table 守卫，
   离线渲染时假定存在（生产库预览场景恒有旧表）。
3. tasks 只动 legacy 行；completed_at **仅当等于旧 end_time**（0002 搬来的）
   才转换——0004 回填的（=updated_at）与桥接 now_utc() 写的一律不碰。
4. 补记 change_log + version+1（ADR-004，device=migration-0005）；
   log_entries/workflow_rules 不在同步世界，不记账（与 0002 同口径）。
5. 幂等：审计表存旧值快照，UPDATE 只选「当前值仍等于旧值」的行，
   重跑不二次转换；downgrade 只还原「清洗后没再动过」的行，审计表随 downgrade 删除。

Revision ID: 0005_timer_utc_cleansing
Revises: 0004_backfill_completed_at
"""

import sqlalchemy as sa
from alembic import context, op

from app.core.clock import local_tz
from app.db.models.base import now_utc

revision = "0005_timer_utc_cleansing"
down_revision = "0004_backfill_completed_at"
branch_labels = None
depends_on = None

AUDIT_LOG = "_migration_0005_log_timer"
AUDIT_TASK = "_migration_0005_task_timer"
AUDIT_RULE = "_migration_0005_rule_timer"
DEVICE = "migration-0005"


def _shift() -> str:
    """本地 → UTC 的 SQLite datetime() 修饰符，如 '-28800 seconds'。"""
    offset = local_tz().utcoffset(now_utc())
    seconds = int(offset.total_seconds()) if offset else 0
    return f"{-seconds} seconds"


def _has_table(bind, name: str) -> bool:
    if context.is_offline_mode():
        return True  # 离线预渲染假定旧表存在（生产库恒有）
    return sa.inspect(bind).has_table(name)


def _completed_match(alias: str, col: str, has_log: bool) -> str:
    """completed_at 是 0002 从旧 end_time 搬来的（而非 0004/桥接写的 UTC）。"""
    if not has_log:
        return "0"
    return (
        f"EXISTS (SELECT 1 FROM {AUDIT_LOG} la WHERE {alias}.client_uuid = 'legacy:' || la.log_id"
        f" AND la.old_end IS NOT NULL AND {col} = datetime(la.old_end))"
    )


def upgrade() -> None:
    bind = op.get_bind()
    shift = _shift()
    if shift == "0 seconds":
        return  # 本地时区即 UTC：无偏移可洗
    has_log = _has_table(bind, "log_entries")
    has_rules = _has_table(bind, "workflow_rules")

    # 1) log_entries.start_time/end_time：本地串 → UTC
    if has_log:
        op.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {AUDIT_LOG} ("
                " log_id INTEGER PRIMARY KEY, old_start TEXT, old_end TEXT)"
            )
        )
        op.execute(
            sa.text(
                f"INSERT OR IGNORE INTO {AUDIT_LOG} (log_id, old_start, old_end)"
                " SELECT id, start_time, end_time FROM log_entries"
                " WHERE start_time IS NOT NULL OR end_time IS NOT NULL"
            )
        )
        op.execute(
            sa.text(
                "UPDATE log_entries SET"
                " start_time = CASE WHEN start_time IS NOT NULL THEN datetime(start_time, :shift) END,"
                " end_time = CASE WHEN end_time IS NOT NULL THEN datetime(end_time, :shift) END"
                f" WHERE id IN (SELECT a.log_id FROM {AUDIT_LOG} a JOIN log_entries l ON l.id = a.log_id"
                " WHERE l.start_time IS a.old_start AND l.end_time IS a.old_end)"
            ).bindparams(shift=shift)
        )

    # 2) tasks（legacy 行）：started/ended 全转；completed 仅 0002 搬来的才转
    op.execute(
        sa.text(
            f"CREATE TABLE IF NOT EXISTS {AUDIT_TASK} ("
            " task_id INTEGER PRIMARY KEY, old_started TIMESTAMP, old_ended TIMESTAMP,"
            " old_completed TIMESTAMP)"
        )
    )
    op.execute(
        sa.text(
            f"INSERT OR IGNORE INTO {AUDIT_TASK} (task_id, old_started, old_ended, old_completed)"
            " SELECT t.id, t.started_at, t.ended_at, t.completed_at FROM tasks t"
            " WHERE t.client_uuid LIKE 'legacy:%' AND (t.started_at IS NOT NULL OR t.ended_at IS NOT NULL"
            f" OR {_completed_match('t', 't.completed_at', has_log)})"
        )
    )
    # 先记账后 UPDATE：patch 只含实际被转换的字段（显式 null 会误导对端清空，D8）
    completed_case = (
        "CASE WHEN a.old_completed IS NOT NULL AND"
        f" {_completed_match('t', 'a.old_completed', has_log)} THEN"
        " '\"completed_at\":\"' || replace(CAST(datetime(a.old_completed, :shift) AS TEXT), ' ', 'T') || '\",' ELSE '' END"
        if has_log
        else "''"
    )
    op.execute(
        sa.text(
            "INSERT INTO change_log (entity_type, entity_id, op, owner_id, actor_id,"
            " patch, version_after, device_id, ts)"
            " SELECT 'task', CAST(t.id AS TEXT), 'update', t.owner_id, t.owner_id,"
            " '{' || rtrim("
            " CASE WHEN a.old_started IS NOT NULL THEN"
            "  '\"started_at\":\"' || replace(CAST(datetime(a.old_started, :shift) AS TEXT), ' ', 'T') || '\",' ELSE '' END ||"
            " CASE WHEN a.old_ended IS NOT NULL THEN"
            "  '\"ended_at\":\"' || replace(CAST(datetime(a.old_ended, :shift) AS TEXT), ' ', 'T') || '\",' ELSE '' END ||"
            f" {completed_case}"
            " , ',') || '}',"
            f" t.version + 1, '{DEVICE}', :ts"
            f" FROM {AUDIT_TASK} a JOIN tasks t ON t.id = a.task_id"
            " WHERE t.started_at IS a.old_started AND t.ended_at IS a.old_ended"
            " AND t.completed_at IS a.old_completed"
        ).bindparams(shift=shift, ts=now_utc())
    )
    op.execute(
        sa.text(
            "UPDATE tasks SET"
            " started_at = CASE WHEN started_at IS NOT NULL THEN datetime(started_at, :shift) END,"
            " ended_at = CASE WHEN ended_at IS NOT NULL THEN datetime(ended_at, :shift) END,"
            f" completed_at = CASE WHEN {_completed_match('tasks', 'tasks.completed_at', has_log)}"
            "  THEN datetime(completed_at, :shift) ELSE completed_at END,"
            " version = version + 1"
            f" WHERE id IN (SELECT a.task_id FROM {AUDIT_TASK} a JOIN tasks t ON t.id = a.task_id"
            " WHERE t.started_at IS a.old_started AND t.ended_at IS a.old_ended"
            " AND t.completed_at IS a.old_completed)"
        ).bindparams(shift=shift)
    )

    # 3) workflow_rules.last_run_at：显示元数据，同样归一 UTC（前端已改按 UTC 解析）
    if has_rules:
        op.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {AUDIT_RULE} ("
                " rule_id INTEGER PRIMARY KEY, old_last_run TEXT NOT NULL)"
            )
        )
        op.execute(
            sa.text(
                f"INSERT OR IGNORE INTO {AUDIT_RULE} (rule_id, old_last_run)"
                " SELECT id, last_run_at FROM workflow_rules WHERE last_run_at IS NOT NULL"
            )
        )
        op.execute(
            sa.text(
                "UPDATE workflow_rules SET last_run_at = datetime(last_run_at, :shift)"
                f" WHERE id IN (SELECT a.rule_id FROM {AUDIT_RULE} a JOIN workflow_rules w ON w.id = a.rule_id"
                " WHERE w.last_run_at = a.old_last_run)"
            ).bindparams(shift=shift)
        )


def downgrade() -> None:
    bind = op.get_bind()
    shift = _shift()
    # 只还原「清洗后没再动过」的行：当前值仍等于清洗写入值（或未被转换的旧值）
    if _has_table(bind, AUDIT_TASK):
        has_log_audit = _has_table(bind, AUDIT_LOG)
        op.execute(
            sa.text(
                "UPDATE tasks SET"
                f" started_at = (SELECT a.old_started FROM {AUDIT_TASK} a WHERE a.task_id = tasks.id),"
                f" ended_at = (SELECT a.old_ended FROM {AUDIT_TASK} a WHERE a.task_id = tasks.id),"
                f" completed_at = CASE WHEN {_completed_match('tasks', f'(SELECT a.old_completed FROM {AUDIT_TASK} a WHERE a.task_id = tasks.id)', has_log_audit)}"
                f"  THEN (SELECT a.old_completed FROM {AUDIT_TASK} a WHERE a.task_id = tasks.id)"
                "  ELSE completed_at END,"
                " version = version - 1"
                f" WHERE id IN (SELECT a.task_id FROM {AUDIT_TASK} a JOIN tasks t ON t.id = a.task_id"
                " WHERE t.started_at IS (CASE WHEN a.old_started IS NOT NULL THEN datetime(a.old_started, :shift) END)"
                "  AND t.ended_at IS (CASE WHEN a.old_ended IS NOT NULL THEN datetime(a.old_ended, :shift) END)"
                "  AND (t.completed_at IS a.old_completed OR t.completed_at = datetime(a.old_completed, :shift)))"
            ).bindparams(shift=shift)
        )
    if _has_table(bind, AUDIT_LOG):
        op.execute(
            sa.text(
                "UPDATE log_entries SET"
                f" start_time = (SELECT a.old_start FROM {AUDIT_LOG} a WHERE a.log_id = log_entries.id),"
                f" end_time = (SELECT a.old_end FROM {AUDIT_LOG} a WHERE a.log_id = log_entries.id)"
                f" WHERE id IN (SELECT a.log_id FROM {AUDIT_LOG} a JOIN log_entries l ON l.id = a.log_id"
                " WHERE l.start_time IS (CASE WHEN a.old_start IS NOT NULL THEN datetime(a.old_start, :shift) END)"
                "  AND l.end_time IS (CASE WHEN a.old_end IS NOT NULL THEN datetime(a.old_end, :shift) END))"
            ).bindparams(shift=shift)
        )
    if _has_table(bind, AUDIT_RULE):
        op.execute(
            sa.text(
                "UPDATE workflow_rules SET"
                f" last_run_at = (SELECT a.old_last_run FROM {AUDIT_RULE} a WHERE a.rule_id = workflow_rules.id)"
                f" WHERE id IN (SELECT a.rule_id FROM {AUDIT_RULE} a JOIN workflow_rules w ON w.id = a.rule_id"
                " WHERE w.last_run_at = datetime(a.old_last_run, :shift))"
            ).bindparams(shift=shift)
        )
    op.execute(sa.text(f"DELETE FROM change_log WHERE device_id = '{DEVICE}'"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {AUDIT_LOG}"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {AUDIT_TASK}"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {AUDIT_RULE}"))
