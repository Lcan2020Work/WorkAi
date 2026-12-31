"""change_log 压缩（M5-E / PROD §5.5 / ADR-004 代价）。

保留规则（三条取并集 —— 任何设备从 cursor=0 全量重拉都能重建正确状态）：
  1. 窗口内（ts >= now - retention_days）全部行；
  2. 每实体（entity_type + entity_id）最新一条 —— 当前状态的唯一载体；
  3. 全部 delete 墓碑 —— 其余设备据此删除本地副本，不会「复活」。
其余窗口外旧行删除。**删除不重置自增序列**：全局最大 id 的行必被规则 1/2/3 之一保留，
SQLite 的 rowid 复用发生在「最大行被删」时，此处不会发生——新行 id 恒大于历史最大游标
（游标单调不回退）。

被删掉的最大 id 持久化到 `app_settings['sync.min_cursor']`：/sync/state 与 /sync/changes
都返回 min_cursor；客户端 cursor < min_cursor 说明它错过了已删除的段，必须走全量基线
（前端 entityCache.rebaseline，**不清本地库**）。

作业入口：scripts/compact_changelog.py（宿主 cron 每日一跑）。
"""

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import and_, delete, func, select
from sqlalchemy.orm import Session

from app.db.models import AppSetting, ChangeLog
from app.db.models.base import now_utc

MIN_CURSOR_KEY = "sync.min_cursor"


def read_min_cursor(session: Session) -> int:
    """压缩水位（app_settings KV 读口；未压过 = 0）。异常值按 0 兜底（宁可走全量基线）。"""
    row = session.get(AppSetting, MIN_CURSOR_KEY)
    if row is None or row.value is None:
        return 0
    try:
        return max(0, int(row.value))
    except (TypeError, ValueError):
        return 0


def compact_change_log(
    session: Session,
    *,
    retention_days: int,
    now: Optional[datetime] = None,
    dry_run: bool = False,
) -> dict:
    """按保留规则删旧行并推进 min_cursor（同一事务；dry_run 只统计）。

    调用方负责 commit（scripts 走 session_scope，测试走 UoW 会话）。
    """
    if retention_days <= 0:
        raise ValueError("retention_days 必须 > 0")
    cutoff = (now or now_utc()) - timedelta(days=retention_days)
    total_before = int(session.execute(select(func.count()).select_from(ChangeLog)).scalar() or 0)

    latest_ids = (
        select(func.max(ChangeLog.id).label("max_id"))
        .group_by(ChangeLog.entity_type, ChangeLog.entity_id)
        .subquery()
    )
    doomed = and_(
        ChangeLog.ts < cutoff,
        ChangeLog.op != "delete",
        ChangeLog.id.not_in(select(latest_ids.c.max_id)),
    )
    stats = session.execute(select(func.count(ChangeLog.id), func.max(ChangeLog.id)).where(doomed)).one()
    deleted = int(stats[0] or 0)
    max_deleted = int(stats[1] or 0)

    current_min = read_min_cursor(session)
    if not dry_run and deleted > 0:
        session.execute(delete(ChangeLog).where(doomed))
        new_min = max(current_min, max_deleted)
        row = session.get(AppSetting, MIN_CURSOR_KEY)
        if row is None:
            session.add(AppSetting(key=MIN_CURSOR_KEY, value=new_min))
        else:
            row.value = new_min
        current_min = new_min

    return {
        "cutoff": cutoff.isoformat(),
        "retention_days": retention_days,
        "dry_run": bool(dry_run),
        "total_before": total_before,
        "kept": total_before - deleted,
        "deleted": deleted,
        "max_deleted_id": max_deleted,
        "min_cursor": current_min,
    }
