"""变更流写入：所有实体写入都必须与业务写处于同一事务（UoW 保证）。"""

from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ChangeLog


class ChangeLogRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        entity_type: str,
        entity_id: Any,
        op: str,
        *,
        owner_id: Optional[int] = None,
        actor_id: Optional[int] = None,
        patch: Optional[Dict[str, Any]] = None,
        version_after: Optional[int] = None,
        device_id: Optional[str] = None,
        client_op_id: Optional[str] = None,
    ) -> int:
        row = ChangeLog(
            entity_type=entity_type,
            entity_id=str(entity_id),
            op=op,
            owner_id=owner_id,
            actor_id=actor_id,
            patch=patch,
            version_after=version_after,
            device_id=device_id,
            client_op_id=client_op_id,
        )
        self._session.add(row)
        self._session.flush()  # 取回自增游标
        return int(row.id)

    def exists_op(self, client_op_id: Optional[str]) -> bool:
        """幂等判定：同一 client_op_id 重放不再产生副作用。"""
        if not client_op_id:
            return False
        stmt = select(ChangeLog.id).where(ChangeLog.client_op_id == client_op_id).limit(1)
        return self._session.execute(stmt).first() is not None

    def entity_id_of_op(self, client_op_id: Optional[str]) -> Optional[str]:
        """同一 client_op_id 已落库时返回其 entity_id（TD-37：无 client_uuid 列的实体用它做幂等预检）。"""
        if not client_op_id:
            return None
        stmt = select(ChangeLog.entity_id).where(ChangeLog.client_op_id == client_op_id).limit(1)
        return self._session.execute(stmt).scalar_one_or_none()

    def max_cursor(self, owner_id: Optional[int] = None) -> int:
        """当前变更流末端游标（客户端据此判断「我还差多少」）。"""
        stmt = select(func.max(ChangeLog.id))
        if owner_id is not None:
            stmt = stmt.where(ChangeLog.owner_id == owner_id)
        return int(self._session.execute(stmt).scalar() or 0)

    def changes_since(
        self,
        since: int,
        limit: int,
        entity_types: Optional[List[str]] = None,
        owner_id: Optional[int] = None,
    ) -> List[dict]:
        stmt = select(ChangeLog).where(ChangeLog.id > since)
        if entity_types:
            stmt = stmt.where(ChangeLog.entity_type.in_(entity_types))
        if owner_id is not None:
            stmt = stmt.where(ChangeLog.owner_id == owner_id)
        stmt = stmt.order_by(ChangeLog.id.asc()).limit(limit)
        return [
            {
                "cursor": r.id,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "op": r.op,
                "patch": r.patch,
                "version": r.version_after,
                "ts": r.ts.isoformat() if r.ts else None,
            }
            for r in self._session.execute(stmt).scalars().all()
        ]
