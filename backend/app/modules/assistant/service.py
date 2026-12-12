"""AI 助手域服务（M4b-A，AI助手与数据管理 §4）。

三块职责：
1. 会话 / 消息 CRUD（owner 校验：越权直访 403 + denied，复用 `policies.deny`）；
2. SSE 流式对话（§4.2）：producer 线程 + queue + 15s 心跳；断流保留已产出文本；
3. 工具两段式（§4.3）：confirm CAS 幂等 / reject / 24h 惰性过期，audit 一律在
   业务事务**之外**调用（SQLite 双连接写锁纪律，见 services/audit.py）；TD-43 频控
   （每会话窗口提议上限 + 每用户窗口执行上限）挂在同一处，超限不产生副作用。

事件序列：meta → delta* / tool_call → done；流内错误走 error 帧。
"""

import asyncio
import base64
import json
import logging
import queue
import threading
import time
from datetime import datetime, timedelta
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from app.core import clock
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ErrorCode, NotFoundError, RateLimitError
from app.core.policies import deny
from app.db.models import TOOL_CALL_TTL_HOURS, User
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.assistant import rag, tools
from app.modules.assistant.schemas import ChatStreamRequest
from app.services import ai_service, audit

logger = logging.getLogger("workai.assistant")

CONVERSATION_PAGE_SIZE = 20
MESSAGE_PAGE_SIZE = 50
AUTO_TITLE_CHARS = 30
# 打字机参数（§4.2：mock 源 20-40ms/块，保证无 key 环境冒烟可跑）
DELTA_CHUNK_CHARS = 24
DELTA_DELAY_SEC = 0.03
HEARTBEAT_SEC = 15
HISTORY_LIMIT = 12
# TD-43 频控：propose 超额时追加的正文提示（避免「突然不提议」的困惑）
RATE_LIMITED_NOTICE = "（提示：本会话工具提议已触发频率上限，本轮按普通对话处理，稍后再试。）"


# ── 序列化 ──────────────────────────────────────────────────────────────
def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def serialize_conversation(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "last_message_at": _iso(row.last_message_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "version": row.version,
    }


def serialize_message(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "role": row.role,
        "content": row.content or "",
        "source": row.source,
        "usage": row.usage,
        "refs": row.refs,
        "tool_call_id": row.tool_call_id,
        "tool_name": row.tool_name,
        "tool_args": row.tool_args,
        "tool_status": row.tool_status,
        "tool_result": row.tool_result,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


# ── 会话 cursor（keyset：last_message_at|id，base64）────────────────────
def encode_conversation_cursor(ts: datetime, last_id: int) -> str:
    raw = f"{ts.isoformat()}|{last_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_conversation_cursor(raw: Optional[str]) -> Optional[Tuple[datetime, int]]:
    if not raw:
        return None
    try:
        ts_part, id_part = base64.urlsafe_b64decode(str(raw).encode()).decode().rsplit("|", 1)
        return datetime.fromisoformat(ts_part), int(id_part)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def _auto_title(query: str) -> str:
    first = (query or "").strip().splitlines()[0] if query.strip() else ""
    return first[:AUTO_TITLE_CHARS] or "新对话"


# ── 工具调用频控（TD-43：滚动窗口，账本=assistant_messages）──────────
def _rate_window_start() -> Optional[datetime]:
    """滚动窗口起点；窗口分钟数 <=0 返回 None（关闭频控）。"""
    minutes = int(get_settings().ai_tool_rate_window_min or 0)
    if minutes <= 0:
        return None
    return now_utc() - timedelta(minutes=minutes)


def _propose_quota_exceeded(uow: UnitOfWork, conversation_id: int, owner_id: int) -> bool:
    """每会话窗口内的提议额度判断（TD-43；limit <=0 不限制）。"""
    limit = int(get_settings().ai_tool_propose_limit or 0)
    since = _rate_window_start()
    if limit <= 0 or since is None:
        return False
    return uow.conversations.count_tool_proposals(conversation_id, owner_id, since) >= limit


def _execute_quota_exceeded(uow: UnitOfWork, owner_id: Optional[int]) -> bool:
    """每用户窗口内的执行额度判断（TD-43；limit <=0 不限制）。

    并发口径：计数与 CAS 同事务、SQLite 写串行，极端并发最多多执行 1 次
    （不引跨进程锁）；幂等重放 / expired / rejected 不占额度。
    """
    limit = int(get_settings().ai_tool_execute_limit or 0)
    since = _rate_window_start()
    if limit <= 0 or since is None:
        return False
    return uow.conversations.count_tool_executions(owner_id, since) >= limit


def _load_owned_conversation(
    uow: UnitOfWork, user: User, conversation_id: int
) -> Any:
    row = uow.conversations.get(conversation_id)
    if row is None:
        raise NotFoundError("会话不存在", code="CONVERSATION_NOT_FOUND")
    if row.owner_id != int(user.id):
        deny(
            user,
            "ai:use",
            target_type="conversation",
            target_id=conversation_id,
            message="无权访问该会话",
            detail="会话归属他人",
        )
    return row


# ── 会话 / 消息 CRUD（§4.1）────────────────────────────────────────────
def create_conversation(uow: UnitOfWork, user: User, title: Optional[str] = None) -> Dict[str, Any]:
    row = uow.conversations.create(int(user.id), (title or "新对话").strip()[:200] or "新对话")
    return serialize_conversation(row)


def list_conversations(
    uow: UnitOfWork,
    user: User,
    *,
    cursor: Optional[str] = None,
    size: int = CONVERSATION_PAGE_SIZE,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    keyset = decode_conversation_cursor(cursor)
    rows, next_keyset = uow.conversations.list_page(int(user.id), cursor=keyset, size=size)
    next_cursor = (
        encode_conversation_cursor(*next_keyset) if next_keyset is not None else None
    )
    return [serialize_conversation(r) for r in rows], next_cursor


def get_conversation_detail(
    uow: UnitOfWork,
    user: User,
    conversation_id: int,
    *,
    cursor: Optional[int] = None,
    size: int = MESSAGE_PAGE_SIZE,
) -> Dict[str, Any]:
    row = _load_owned_conversation(uow, user, conversation_id)
    messages, next_cursor = uow.conversations.list_messages(
        conversation_id, before_id=cursor, size=size
    )
    return {
        "conversation": serialize_conversation(row),
        "messages": [serialize_message(m) for m in messages],
        "next_cursor": next_cursor,
    }


def rename_conversation(
    uow: UnitOfWork, user: User, conversation_id: int, title: str
) -> Dict[str, Any]:
    row = _load_owned_conversation(uow, user, conversation_id)
    uow.conversations.rename(row, title.strip()[:200])
    return serialize_conversation(row)


def delete_conversation(uow: UnitOfWork, user: User, conversation_id: int) -> None:
    row = _load_owned_conversation(uow, user, conversation_id)
    uow.conversations.soft_delete(row)


# ── /ai 数据源切换（A 批）：tasks → legacy logs 结构（响应结构零变化）────
def build_context_logs(uow: UnitOfWork, owner_id: int, *, limit: int = 50) -> List[Dict[str, Any]]:
    rows, _, _ = uow.tasks.list_page_scoped([owner_id], size=limit)
    logs: List[Dict[str, Any]] = []
    for task in rows:
        day = task.work_date or (task.created_at.date() if task.created_at else clock.local_today())
        due = task.due_date.isoformat() if task.due_date else None
        logs.append(
            {
                "date": day.isoformat(),
                "type": task.status,
                "project": task.project.name if task.project else None,
                "title": task.title,
                "due_date": due,
            }
        )
    return logs


def chat_once(user: User, query: str) -> Tuple[str, str]:
    """/ai/chat 存量兼容：内部切新装配（tasks 口径），非流式整段返回。"""
    with UnitOfWork() as uow:
        context_logs = build_context_logs(uow, int(user.id))
    return ai_service.chat(query, context_logs)


def history_messages(uow: UnitOfWork, conversation_id: int, *, limit: int = HISTORY_LIMIT) -> List[Dict[str, str]]:
    messages, _ = uow.conversations.list_messages(conversation_id, size=limit)
    return [
        {"role": m.role, "content": m.content or ""}
        for m in messages
        if m.role in ("user", "assistant") and (m.content or "").strip()
    ]


# ── SSE 流式（§4.2 / D-29）──────────────────────────────────────────────
class _StreamDenied(Exception):
    """流内越权：事务内只抛，audit 由线程函数在事务外补记（写锁纪律）。"""

    def __init__(self, permission: str, message: str, target_id: Any) -> None:
        super().__init__(message)
        self.permission = permission
        self.message = message
        self.target_id = target_id


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _emit_deltas(
    q: "queue.Queue[Tuple[str, Optional[Dict[str, Any]]]]",
    stop: threading.Event,
    text: str,
) -> str:
    """按块发 delta；客户端断开（stop）时返回已发出部分，供落库。"""
    sent: List[str] = []
    for start in range(0, len(text), DELTA_CHUNK_CHARS):
        if stop.is_set():
            break
        piece = text[start : start + DELTA_CHUNK_CHARS]
        q.put(("delta", {"text": piece}))
        sent.append(piece)
        if DELTA_DELAY_SEC:
            time.sleep(DELTA_DELAY_SEC)
    return "".join(sent)


def _chat_turn(
    uow: UnitOfWork,
    user: User,
    payload: ChatStreamRequest,
    q: "queue.Queue[Tuple[str, Optional[Dict[str, Any]]]]",
    stop: threading.Event,
    audits: List[Tuple[str, str, str, Any, str]],
) -> None:
    """一轮对话（producer 线程内、独立事务）：落消息 → meta → 生成 → done。"""
    owner_id = int(user.id)
    now = now_utc()

    if payload.conversation_id is not None:
        conv = uow.conversations.get(int(payload.conversation_id))
        if conv is None:
            raise NotFoundError("会话不存在", code="CONVERSATION_NOT_FOUND")
        if conv.owner_id != owner_id:
            raise _StreamDenied("ai:use", "无权访问该会话", payload.conversation_id)
    else:
        conv = uow.conversations.create(owner_id, _auto_title(payload.query))
    uow.conversations.touch(conv, now)

    uow.conversations.add_message(conv.id, owner_id, role="user", content=payload.query)

    rag_text, refs = ("", [])
    if payload.use_rag:
        rag_text, refs = rag.retrieve(uow, user, payload.query)

    proposal = tools.suggest_tool(payload.query)
    suppressed = False
    if proposal is not None and _propose_quota_exceeded(uow, int(conv.id), owner_id):
        # TD-43：窗口内提议超额 → 降级普通对话；审计在事务外统一补记（_producer）
        proposal = None
        suppressed = True
        audits.append(
            (
                "ai.tool.rate_limited",
                "denied",
                "conversation",
                conv.id,
                f"propose limit {get_settings().ai_tool_propose_limit}"
                f"/{get_settings().ai_tool_rate_window_min}min",
            )
        )
    source = "model" if get_settings().openai_api_key else "mock"

    tool_payload = None
    tool_call_id: Optional[str] = None
    if proposal is not None:
        name, args = proposal
        tool_call_id = tools.new_tool_call_id()
        text = tools.propose_text(name, args)
        tool_payload = {
            "tool_call_id": tool_call_id,
            "tool_name": name,
            "tool_args": args,
            "tool_status": "proposed",
        }
        message = uow.conversations.add_message(
            conv.id,
            owner_id,
            role="assistant",
            content=text,
            source=source,
            refs=refs or None,
            tool=tool_payload,
        )
        audits.append((f"ai.tool.{name}", "ok", "tool_call", tool_call_id, "proposed"))
    else:
        message = uow.conversations.add_message(
            conv.id, owner_id, role="assistant", content="", source=source, refs=refs or None
        )

    q.put(
        (
            "meta",
            {
                "conversation_id": conv.id,
                "message_id": message.id,
                "source": source,
                "refs": refs or None,
            },
        )
    )

    if proposal is not None and tool_call_id is not None:
        sent = _emit_deltas(q, stop, message.content)
        message.content = sent
        q.put(
            (
                "tool_call",
                {
                    "tool_call_id": tool_call_id,
                    "name": proposal[0],
                    "args": proposal[1],
                },
            )
        )
        q.put(("done", {"message_id": message.id, "conversation_id": conv.id, "source": source}))
        return

    history = history_messages(uow, conv.id)[:-1]  # 去掉刚落的 user 行（query 已单独传）
    reply, actual_source = ai_service.chat(
        payload.query,
        build_context_logs(uow, owner_id),
        extra_context=rag_text,
        history=history,
    )
    if suppressed:
        reply = f"{reply}\n\n{RATE_LIMITED_NOTICE}"
    message.source = actual_source
    sent = _emit_deltas(q, stop, reply)
    # 断流也落已产出部分（§4.2「服务端停止生成并把已产出的部分文本落库」）
    message.content = sent
    q.put(
        (
            "done",
            {
                "message_id": message.id,
                "conversation_id": conv.id,
                "source": actual_source,
                "refs": refs or None,
            },
        )
    )


def _producer(
    user: User,
    payload: ChatStreamRequest,
    q: "queue.Queue[Tuple[str, Optional[Dict[str, Any]]]]",
    stop: threading.Event,
) -> None:
    audits: List[Tuple[str, str, str, Any, str]] = []
    try:
        with UnitOfWork() as uow:
            _chat_turn(uow, user, payload, q, stop, audits)
    except _StreamDenied as exc:
        audit.record(
            exc.permission,
            result="denied",
            actor_id=user.id,
            actor_name=user.username,
            target_type="conversation",
            target_id=exc.target_id,
            detail=exc.message,
        )
        q.put(("error", {"code": ErrorCode.ACL_DENIED, "message": exc.message}))
    except AppError as exc:
        q.put(("error", {"code": exc.code, "message": exc.message}))
    except Exception:  # noqa: BLE001 —— 流内兜底：已发 meta 之后只能以 error 帧收尾
        logger.exception("AI 流式生成失败")
        q.put(("error", {"code": ErrorCode.INTERNAL_ERROR, "message": "生成失败，请稍后重试"}))
    finally:
        for action, result, target_type, target_id, detail in audits:
            audit.record(
                action,
                result=result,
                actor_id=user.id,
                actor_name=user.username,
                target_type=target_type,
                target_id=target_id,
                detail=detail,
            )
        q.put(("__end__", None))


async def sse_chat_stream(user: User, payload: ChatStreamRequest) -> AsyncGenerator[str, None]:
    """SSE 响应体：心跳 15s（`: ping`），终止帧 `__end__` 由 producer 哨兵触发。"""
    q: "queue.Queue[Tuple[str, Optional[Dict[str, Any]]]]" = queue.Queue()
    stop = threading.Event()
    worker = threading.Thread(
        target=_producer, args=(user, payload, q, stop), name="assistant-sse", daemon=True
    )
    worker.start()
    try:
        while True:
            try:
                kind, data = await asyncio.to_thread(q.get, True, HEARTBEAT_SEC)
            except queue.Empty:
                yield ": ping\n\n"
                continue
            if kind == "__end__":
                break
            yield _sse(kind, data or {})
    finally:
        stop.set()
        worker.join(timeout=2.0)


# ── 工具两段式（§4.3 / D-30）───────────────────────────────────────────
def _audit_tool(
    user: User, tool_call_id: str, name: str, *, result: str, detail: str
) -> None:
    audit.record(
        f"ai.tool.{name}",
        result=result,
        actor_id=user.id,
        actor_name=user.username,
        target_type="tool_call",
        target_id=tool_call_id,
        detail=detail,
    )


def _load_owned_tool(uow: UnitOfWork, user: User, tool_call_id: str) -> Any:
    msg = uow.conversations.get_by_tool_call(tool_call_id)
    if msg is None:
        raise NotFoundError("工具调用不存在", code="TOOL_CALL_NOT_FOUND")
    if msg.owner_id != int(user.id):
        deny(
            user,
            "ai:use",
            target_type="tool_call",
            target_id=tool_call_id,
            message="无权操作该工具调用",
            detail="工具调用归属他人",
        )
    if not msg.tool_name or not msg.tool_status:
        raise ConflictError("该消息不包含工具调用", code="TOOL_CALL_INVALID")
    return msg


def _is_expired(msg: Any) -> bool:
    if msg.created_at is None:
        return False
    return now_utc() - msg.created_at > timedelta(hours=TOOL_CALL_TTL_HOURS)


def _tool_outcome(msg: Any) -> Dict[str, Any]:
    return {
        "tool_call_id": msg.tool_call_id,
        "tool_name": msg.tool_name,
        "tool_status": msg.tool_status,
        "result": msg.tool_result,
    }


def confirm_tool(user: User, tool_call_id: str) -> Dict[str, Any]:
    """确认并执行：CAS proposed→executed 抢占写锁，失败结果同样落库后返回。"""
    outcome: Dict[str, Any] = {}
    denied_exc: Optional[tools.ToolDenied] = None
    error_info: Optional[Dict[str, Any]] = None
    rate_limit_info: Optional[Dict[str, Any]] = None

    with UnitOfWork() as uow:
        msg = _load_owned_tool(uow, user, tool_call_id)
        name = msg.tool_name

        if msg.tool_status == "proposed" and _is_expired(msg):
            uow.conversations.cas_tool_status(
                tool_call_id,
                owner_id=msg.owner_id,
                to_status="expired",
                tool_result={"reason": "expired", "ttl_hours": TOOL_CALL_TTL_HOURS},
            )
            outcome = {"tool_status": "expired"}
        elif msg.tool_status != "proposed":
            # 幂等：已执行返回既有结果；其余状态 409
            if msg.tool_status == "executed":
                outcome = _tool_outcome(msg)
            else:
                raise ConflictError(
                    f"该工具调用已{('被拒绝' if msg.tool_status == 'rejected' else '过期')}，不能再次确认",
                    code="TOOL_CALL_NOT_PENDING",
                    details={"tool_status": msg.tool_status},
                )
        elif _execute_quota_exceeded(uow, msg.owner_id):
            # TD-43：窗口额度耗尽 → 不执行、状态保持 proposed（稍后可重试）；
            # 审计与 429 统一放到事务外（写锁纪律）
            rate_limit_info = {
                "limit": int(get_settings().ai_tool_execute_limit or 0),
                "window_min": int(get_settings().ai_tool_rate_window_min or 0),
            }
        else:
            args = tools.validate_args(name, msg.tool_args or {})
            rowcount = uow.conversations.cas_tool_status(
                tool_call_id, owner_id=msg.owner_id, to_status="executed"
            )
            if rowcount == 0:
                current = uow.conversations.get_by_tool_call(tool_call_id)
                if current is not None and current.tool_status == "executed":
                    outcome = _tool_outcome(current)
                else:
                    raise ConflictError(
                        "该工具调用状态已变更，请刷新",
                        code="TOOL_CALL_NOT_PENDING",
                        details={"tool_status": getattr(current, "tool_status", None)},
                    )
            else:
                # CAS 已持有写锁；工具副作用放 savepoint，失败回滚副作用但不回退状态
                savepoint = uow.session.begin_nested()
                try:
                    result = tools.execute(uow, user, name, args)
                except tools.ToolDenied as exc:
                    savepoint.rollback()
                    denied_exc = exc
                    _set_tool_state(uow, tool_call_id, "rejected", {"denied_reason": exc.message})
                    outcome = {"tool_status": "rejected", "denied_reason": exc.message}
                except AppError as exc:
                    savepoint.rollback()
                    error_info = {"code": exc.code, "message": exc.message}
                    _set_tool_state(uow, tool_call_id, "executed", {"error": error_info})
                    outcome = {"tool_status": "executed", "result": {"error": error_info}}
                else:
                    savepoint.commit()
                    _set_tool_state(uow, tool_call_id, "executed", result)
                    outcome = {"tool_status": "executed", "result": result}

    if rate_limit_info is not None:
        _audit_tool(
            user,
            tool_call_id,
            name,
            result="denied",
            detail=f"rate_limited: {rate_limit_info['limit']}/{rate_limit_info['window_min']}min",
        )
        raise RateLimitError(
            f"工具执行过于频繁（每 {rate_limit_info['window_min']} 分钟最多 "
            f"{rate_limit_info['limit']} 次），请稍后再试",
            details=rate_limit_info,
        )
    if denied_exc is not None:
        _audit_tool(
            user, tool_call_id, name, result="denied", detail=f"denied: {denied_exc.permission}"
        )
        deny(
            user,
            denied_exc.permission,
            target_type="tool_call",
            target_id=tool_call_id,
            message="无权执行该工具",
            detail=denied_exc.message,
        )
    if error_info is not None:
        _audit_tool(
            user,
            tool_call_id,
            name,
            result="error",
            detail=f"error: {error_info['code']}",
        )
        return {
            "tool_call_id": tool_call_id,
            "tool_name": name,
            "tool_status": "executed",
            "result": {"error": error_info},
        }

    _audit_tool(
        user,
        tool_call_id,
        name,
        result="ok",
        detail=f"confirmed: {outcome.get('tool_status', 'executed')}",
    )
    return {
        "tool_call_id": tool_call_id,
        "tool_name": name,
        "tool_status": outcome.get("tool_status", "executed"),
        "result": outcome.get("result"),
    }


def reject_tool(user: User, tool_call_id: str, reason: Optional[str] = None) -> Dict[str, Any]:
    """拒绝工具：CAS proposed→rejected；已拒绝幂等，已执行/过期 409。"""
    with UnitOfWork() as uow:
        msg = _load_owned_tool(uow, user, tool_call_id)
        name = msg.tool_name
        if msg.tool_status == "rejected":
            outcome = _tool_outcome(msg)
        elif msg.tool_status != "proposed":
            raise ConflictError(
                "该工具调用已执行或已过期，不能拒绝",
                code="TOOL_CALL_NOT_PENDING",
                details={"tool_status": msg.tool_status},
            )
        else:
            payload = {"reason": (reason or "").strip()[:200] or "user_rejected"}
            rowcount = uow.conversations.cas_tool_status(
                tool_call_id, owner_id=msg.owner_id, to_status="rejected", tool_result=payload
            )
            if rowcount == 0:
                current = uow.conversations.get_by_tool_call(tool_call_id)
                if current is not None and current.tool_status == "rejected":
                    outcome = _tool_outcome(current)
                else:
                    raise ConflictError(
                        "该工具调用状态已变更，请刷新",
                        code="TOOL_CALL_NOT_PENDING",
                        details={"tool_status": getattr(current, "tool_status", None)},
                    )
            else:
                outcome = {"tool_status": "rejected", "result": payload}

    _audit_tool(user, tool_call_id, name, result="ok", detail="rejected")
    return {
        "tool_call_id": tool_call_id,
        "tool_name": name,
        "tool_status": "rejected",
        "result": outcome.get("result"),
    }


def _set_tool_state(
    uow: UnitOfWork, tool_call_id: str, status: str, result: Dict[str, Any]
) -> None:
    """CAS 之后同事务内修正状态/结果（savepoint 回滚不影响本更新）。"""
    row = uow.conversations.get_by_tool_call(tool_call_id)
    if row is not None:
        row.tool_status = status
        row.tool_result = result
        row.updated_at = now_utc()