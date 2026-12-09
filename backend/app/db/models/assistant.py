"""AI 助手域（M4b-A）：对话与消息两表（AI助手与数据管理 §三.1 / §三.2）。

两张表**不进 sync、不写 change_log**（D-28）：对话/消息是纯在线数据，离线价值低、
合并成本高；与 documents 的差异是连变更流留痕也不做（无同步消费方，防闲聊把
change_log 撑爆）。

工具调用两段式（D-30）落在 assistant_messages 上：
`tool_status` ∈ proposed / executed / rejected / expired，`tool_call_id` 唯一索引是
confirm/reject 的定位键；confirm 用 `UPDATE ... WHERE tool_status='proposed'` 做 CAS，
重复确认返回既有结果（幂等）。
"""

from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, Baseline, TimestampMixin

CONVERSATION_DEFAULT_TITLE = "新对话"

MESSAGE_ROLES = ("user", "assistant")

# 工具调用状态机（AI助手与数据管理 §4.3）：24h 未处理 → expired（惰性判定，不跑定时器）
TOOL_STATUSES = ("proposed", "executed", "rejected", "expired")
TOOL_CALL_TTL_HOURS = 24


class Conversation(Base, Baseline):
    """对话（会话删除 = 软删；软删会话的消息保留，物理清理属保留策略）。"""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 首条用户消息截断 30 字自动命名，可改
    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        default=CONVERSATION_DEFAULT_TITLE,
        server_default=text("'新对话'"),
    )
    # 列表排序键（updated_at 会被改名等操作扰动，故单列）
    last_message_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)


class AssistantMessage(Base, TimestampMixin):
    """消息 + 工具调用状态。

    刻意不继承 Baseline：无软删/版本语义（消息随会话软删而不可见，不做单独墓碑）。
    流式增量在 done 时聚合落库，不逐 token 写（§3.2）。
    """

    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 冗余：scope/归属校验免 join（越权直访 403 + denied，§4.1）
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user / assistant
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    source: Mapped[Optional[str]] = mapped_column(String(10))  # assistant 行：model / mock
    usage: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # {prompt_tokens, completion_tokens}
    refs: Mapped[Optional[list]] = mapped_column(JSON)  # RAG 引用 [{type, id, title, score}]
    # 工具调用（一期一条助手回复最多提议一个工具）
    tool_call_id: Mapped[Optional[str]] = mapped_column(String(36), unique=True, index=True)
    tool_name: Mapped[Optional[str]] = mapped_column(String(40))
    tool_args: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 前端确认卡渲染的唯一来源
    tool_status: Mapped[Optional[str]] = mapped_column(String(16))
    tool_result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # 执行结果或拒绝原因（脱敏）