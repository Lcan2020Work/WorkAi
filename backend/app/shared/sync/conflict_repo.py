"""冲突仓储：冲突记录必须比业务事务「更硬」。

业务事务回滚时，SyncConflict 若写在同一个会话里会一起消失 —— 那等于又回到
「静默丢弃客户端改动」（旧实现的技术债 D1）。因此冲突走独立短事务落库。
"""

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.engine import session_scope
from app.db.models import SyncConflict


class ConflictRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record_durable(self, **fields: Any) -> None:
        """独立事务写入冲突。

        约束：只能在「本会话尚未产生写入」时调用（乐观锁检查正是写之前的第一步）。
        若外层已持有 SQLite 写锁，新连接会互等直至 busy_timeout。
        """
        with session_scope() as session:
            session.add(SyncConflict(**fields))

    def get(self, conflict_id: int, owner_id: Optional[int] = None) -> Optional[SyncConflict]:
        """单取一条（含已 resolved 的，客户端崩溃后重放 resolve 要能拿到同一行）。

        owner 过滤语义与 `open_items` 一致：`owner_id=None` 不过滤（M4 开鉴权前的本机占位用户）。
        """
        stmt = select(SyncConflict).where(SyncConflict.id == conflict_id)
        if owner_id is not None:
            stmt = stmt.where(SyncConflict.owner_id == owner_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def open_items(self, owner_id: Optional[int] = None, limit: int = 20) -> List[SyncConflict]:
        stmt = select(SyncConflict).where(SyncConflict.resolved_at.is_(None))
        if owner_id is not None:
            stmt = stmt.where(SyncConflict.owner_id == owner_id)
        stmt = stmt.order_by(SyncConflict.id.desc()).limit(limit)
        return list(self._session.execute(stmt).scalars().all())

    def count_open(self, owner_id: Optional[int] = None) -> int:
        stmt = select(SyncConflict.id).where(SyncConflict.resolved_at.is_(None))
        if owner_id is not None:
            stmt = stmt.where(SyncConflict.owner_id == owner_id)
        return len(self._session.execute(stmt).all())

    def resolve(self, conflict: SyncConflict, resolution: str) -> Dict[str, Any]:
        from app.db.models.base import now_utc

        conflict.resolved_at = now_utc()
        conflict.resolution = resolution
        self._session.flush()
        return {"id": conflict.id, "resolution": resolution}
