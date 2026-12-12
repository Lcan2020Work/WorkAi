"""assistant 域数据访问（M4b-A）：会话 / 消息 / 工具调用 CAS。

边界约定：
- 会话一律软删过滤（deleted_at IS NULL）；消息不做单独墓碑，随会话查询不可见。
- 工具调用 confirm/reject 的并发正确性由 **CAS UPDATE** 保证
  （`WHERE tool_status='proposed'`），rowcount=0 由服务层回读走幂等/409 分支。
"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.db.models import AssistantMessage, Conversation
from app.db.models.base import now_utc


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ── 会话 ──────────────────────────────────────────────────────────
    def get(self, conversation_id: int) -> Optional[Conversation]:
        return self.session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.deleted_at.is_(None)
            )
        ).scalar_one_or_none()

    def create(self, owner_id: Optional[int], title: str) -> Conversation:
        row = Conversation(owner_id=owner_id, title=title)
        self.session.add(row)
        self.session.flush()
        return row

    def list_page(
        self,
        owner_id: Optional[int],
        *,
        cursor: Optional[Tuple[datetime, int]] = None,
        size: int = 20,
    ) -> Tuple[List[Conversation], Optional[Tuple[datetime, int]]]:
        """按 (last_message_at, id) 倒序 keyset 分页；从未发言的会话用 created_at 兜底排序。

        `last_message_at` 可空（新建未对话），coalesce 后与 cursor 比较保持全序稳定。
        """
        sort_key = func.coalesce(Conversation.last_message_at, Conversation.created_at)
        stmt = select(Conversation).where(
            Conversation.owner_id == owner_id, Conversation.deleted_at.is_(None)
        )
        if cursor is not None:
            ts, last_id = cursor
            stmt = stmt.where(or_(sort_key < ts, and_(sort_key == ts, Conversation.id < last_id)))
        stmt = stmt.order_by(sort_key.desc(), Conversation.id.desc()).limit(size + 1)
        rows = list(self.session.execute(stmt).scalars())
        has_more = len(rows) > size
        rows = rows[:size]
        next_cursor: Optional[Tuple[datetime, int]] = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = (last.last_message_at or last.created_at, int(last.id))
        return rows, next_cursor

    def rename(self, row: Conversation, title: str) -> None:
        row.title = title
        row.version += 1
        row.updated_at = now_utc()

    def soft_delete(self, row: Conversation) -> None:
        # 软删会话的消息保留（物理清理属保留策略），仅切可见性
        row.deleted_at = now_utc()
        row.version += 1
        row.updated_at = now_utc()

    def touch(self, row: Conversation, at: datetime) -> None:
        row.last_message_at = at

    def count_messages(self, conversation_id: int) -> int:
        return (
            self.session.execute(
                select(func.count(AssistantMessage.id)).where(
                    AssistantMessage.conversation_id == conversation_id
                )
            ).scalar()
            or 0
        )

    # ── 消息 ──────────────────────────────────────────────────────────
    def add_message(
        self,
        conversation_id: int,
        owner_id: Optional[int],
        *,
        role: str,
        content: str = "",
        source: Optional[str] = None,
        usage: Optional[Dict[str, Any]] = None,
        refs: Optional[Sequence[Dict[str, Any]]] = None,
        tool: Optional[Dict[str, Any]] = None,
    ) -> AssistantMessage:
        row = AssistantMessage(
            conversation_id=conversation_id,
            owner_id=owner_id,
            role=role,
            content=content,
            source=source,
            usage=usage,
            refs=list(refs) if refs else None,
            tool_call_id=(tool or {}).get("tool_call_id"),
            tool_name=(tool or {}).get("tool_name"),
            tool_args=(tool or {}).get("tool_args"),
            tool_status=(tool or {}).get("tool_status"),
            tool_result=(tool or {}).get("tool_result"),
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get_message(self, message_id: int) -> Optional[AssistantMessage]:
        return self.session.get(AssistantMessage, message_id)

    def get_by_tool_call(self, tool_call_id: str) -> Optional[AssistantMessage]:
        return self.session.execute(
            select(AssistantMessage).where(AssistantMessage.tool_call_id == tool_call_id)
        ).scalar_one_or_none()

    def list_messages(
        self,
        conversation_id: int,
        *,
        before_id: Optional[int] = None,
        size: int = 50,
    ) -> Tuple[List[AssistantMessage], Optional[int]]:
        """按 id 向旧翻页；返回 [升序展示顺序, next_cursor=最旧一条 id]。"""
        stmt = select(AssistantMessage).where(AssistantMessage.conversation_id == conversation_id)
        if before_id is not None:
            stmt = stmt.where(AssistantMessage.id < before_id)
        stmt = stmt.order_by(AssistantMessage.id.desc()).limit(size + 1)
        rows = list(self.session.execute(stmt).scalars())
        has_more = len(rows) > size
        rows = rows[:size]
        next_cursor = int(rows[-1].id) if (has_more and rows) else None
        return list(reversed(rows)), next_cursor

    # ── 工具调用状态机 ───────────────────────────────────────────────
    def cas_tool_status(
        self,
        tool_call_id: str,
        *,
        owner_id: Optional[int],
        to_status: str,
        tool_result: Optional[Dict[str, Any]] = None,
    ) -> int:
        """`proposed → to_status` 的 CAS；rowcount=0 表示状态已被并发改动（回读取代）。"""
        stmt = (
            update(AssistantMessage)
            .where(
                AssistantMessage.tool_call_id == tool_call_id,
                AssistantMessage.owner_id == owner_id,
                AssistantMessage.tool_status == "proposed",
            )
            .values(tool_status=to_status, tool_result=tool_result, updated_at=now_utc())
        )
        rowcount = self.session.execute(stmt).rowcount
        # identity map 里的旧对象不得再被返回（CAS 成功与否以 rowcount 为准）
        self.session.expire_all()
        return rowcount

    def set_tool_result(self, message_id: int, tool_result: Dict[str, Any]) -> None:
        row = self.session.get(AssistantMessage, message_id)
        if row is not None:
            row.tool_result = tool_result
            row.updated_at = now_utc()

    # ── 频控窗口计数（TD-43：账本就是消息表，不另建限流表）─────────────
    def count_tool_proposals(
        self, conversation_id: int, owner_id: Optional[int], since: datetime
    ) -> int:
        """窗口内本会话的工具提议数（`tool_call_id` 非空 = 提议行）。"""
        return (
            self.session.execute(
                select(func.count(AssistantMessage.id)).where(
                    AssistantMessage.conversation_id == conversation_id,
                    AssistantMessage.owner_id == owner_id,
                    AssistantMessage.tool_call_id.is_not(None),
                    AssistantMessage.created_at >= since,
                )
            ).scalar()
            or 0
        )

    def count_tool_executions(self, owner_id: Optional[int], since: datetime) -> int:
        """窗口内本人实际执行数（CAS 落 executed 时刷新 `updated_at`，即执行时刻）。"""
        return (
            self.session.execute(
                select(func.count(AssistantMessage.id)).where(
                    AssistantMessage.owner_id == owner_id,
                    AssistantMessage.tool_status == "executed",
                    AssistantMessage.updated_at >= since,
                )
            ).scalar()
            or 0
        )