"""审计查看（AI助手与数据管理 §6.6，M4b-D）：`audit:read` 的只读查询。

过滤口径：action 前缀（`backup.` 这类域族）、actor 用户名模糊、result 精确、
from/to 按本地日历日换算 UTC 半开区间（clock.day_bounds_utc）。游标 = id 降序
（最新在前）；detail 原样返回（写入侧已脱敏，见 services/audit.py）。
"""

from datetime import date
from typing import Optional

from sqlalchemy import func, select

from app.core.clock import day_bounds_utc
from app.core.errors import ValidationError
from app.db.engine import session_scope
from app.db.models import AuditLog


def _parse_day(raw: Optional[str], field: str) -> Optional[date]:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationError(f"{field} 日期格式应为 YYYY-MM-DD") from None


def _serialize(row: AuditLog) -> dict:
    return {
        "id": int(row.id),
        "actor_id": int(row.actor_id) if row.actor_id is not None else None,
        "actor_name": row.actor_name,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "result": row.result,
        "detail": row.detail,
        "ip": row.ip,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_audit_logs(
    *,
    action: Optional[str] = None,
    actor: Optional[str] = None,
    result: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    cursor: Optional[int] = None,
    page_size: int = 50,
) -> dict:
    """审计列表（倒序 + 游标翻页）。返回 {items, total, next_cursor, page_size}。"""
    page_size = max(1, min(int(page_size or 50), 200))
    with session_scope() as session:
        filters = []
        if action:
            filters.append(AuditLog.action.like(f"{action.strip()}%"))
        if actor:
            filters.append(AuditLog.actor_name.like(f"%{actor.strip()}%"))
        if result:
            filters.append(AuditLog.result == result.strip())
        start_day = _parse_day(date_from, "from")
        if start_day is not None:
            start_utc, _ = day_bounds_utc(start_day)
            filters.append(AuditLog.created_at >= start_utc)
        end_day = _parse_day(date_to, "to")
        if end_day is not None:
            _, end_utc = day_bounds_utc(end_day)
            filters.append(AuditLog.created_at < end_utc)

        total = session.execute(select(func.count()).select_from(AuditLog).where(*filters)).scalar_one()
        page_filters = list(filters)
        if cursor:
            page_filters.append(AuditLog.id < int(cursor))
        rows = (
            session.execute(
                select(AuditLog)
                .where(*page_filters)
                .order_by(AuditLog.id.desc())
                .limit(page_size + 1)
            )
            .scalars()
            .all()
        )
        has_more = len(rows) > page_size
        items = [_serialize(row) for row in rows[:page_size]]
        next_cursor = int(rows[page_size - 1].id) if has_more and items else None
    return {
        "items": items,
        "total": int(total or 0),
        "next_cursor": next_cursor,
        "page_size": page_size,
    }