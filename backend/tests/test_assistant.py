"""M4b-A：AI 助手域（会话 CRUD / SSE 对话 / 工具两段式 / RAG / /ai 新口径）。

口径（AI助手与数据管理 §4）：
- SSE 事件序列 meta → delta* / tool_call → done；mock 源分块流式（无 key 冒烟可跑）；
- 工具两段式：proposed → confirm(CAS, 幂等) → executed；reject → rejected；24h → expired；
- 「AI 写操作 100% 留痕」：audit_logs(action='ai.tool.<name>')；
- RAG 隐私：他人未发布文档永不进检索，published 可进；refs 随事件回传。
"""

import json
import sqlite3
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import AssistantMessage, AuditLog, Conversation, Document, Task, User
from app.db.uow import UnitOfWork
from app.services import jobs, search_service

PASSWORD = "Passw0rd-123"


def _create_user(username="alice", role="member", **overrides) -> int:
    with session_scope() as session:
        user = User(
            username=username,
            display_name=username.title(),
            role=role,
            password_hash=security.hash_password(PASSWORD),
            **overrides,
        )
        session.add(user)
        session.flush()
        return int(user.id)


def _login(client, username="alice"):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD, "device_name": "pytest"},
    )


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _token(client, username="alice") -> dict:
    return _bearer(_login(client, username).json()["data"]["access_token"])


def _audits(*, action=None, result=None):
    with session_scope() as session:
        stmt = select(AuditLog).order_by(AuditLog.id)
        if action:
            stmt = stmt.where(AuditLog.action == action)
        if result:
            stmt = stmt.where(AuditLog.result == result)
        return list(session.execute(stmt).scalars())


def _parse_sse(text: str) -> list:
    """SSE 文本 → [(event, data), ...]（跳过 `: ping` 注释行）。"""
    events = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block or block.startswith(":"):
            continue
        event, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: ") :].strip()
            elif line.startswith("data: "):
                data = json.loads(line[len("data: ") :])
        if event and data is not None:
            events.append((event, data))
    return events


def _chat(client, headers, payload) -> list:
    resp = client.post("/api/v1/assistant/chat/stream", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    # TD-42（M5-B）：SSE 服务端侧兜底声明不缓冲（nginx proxy_buffering off 之外的响应头）且禁缓存
    assert resp.headers.get("x-accel-buffering") == "no"
    assert "no-cache" in resp.headers.get("cache-control", "")
    return _parse_sse(resp.text)


def _tool_status(tool_call_id: str):
    with session_scope() as session:
        row = session.execute(
            select(AssistantMessage).where(AssistantMessage.tool_call_id == tool_call_id)
        ).scalar_one()
        return row.tool_status, row.tool_result


def test_conversation_crud_and_soft_delete(auth_env, client):
    """会话 CRUD：创建 201 / 列表 / 改名 / 软删后列表与详情均不可见。"""
    _create_user()
    headers = _token(client)

    created = client.post("/api/v1/assistant/conversations", json={"title": "测试会话"}, headers=headers)
    assert created.status_code == 201
    conv_id = created.json()["data"]["id"]

    listed = client.get("/api/v1/assistant/conversations", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["data"]] == [conv_id]

    renamed = client.patch(
        f"/api/v1/assistant/conversations/{conv_id}", json={"title": "改名后"}, headers=headers
    )
    assert renamed.status_code == 200
    assert renamed.json()["data"]["title"] == "改名后"

    deleted = client.delete(f"/api/v1/assistant/conversations/{conv_id}", headers=headers)
    assert deleted.status_code == 200
    assert client.get("/api/v1/assistant/conversations", headers=headers).json()["data"] == []
    assert client.get(f"/api/v1/assistant/conversations/{conv_id}", headers=headers).status_code == 404


def test_conversation_owner_isolation(auth_env, client):
    """越权直访他人会话：403 + ACL_DENIED + denied 审计（不用 404 掩盖）。"""
    alice = _create_user(username="alice")
    _create_user(username="bob")
    alice_headers = _token(client, "alice")
    bob_headers = _token(client, "bob")

    conv_id = client.post(
        "/api/v1/assistant/conversations", json={"title": "alice 的会话"}, headers=alice_headers
    ).json()["data"]["id"]

    for method, url in (
        ("get", f"/api/v1/assistant/conversations/{conv_id}"),
        ("patch", f"/api/v1/assistant/conversations/{conv_id}"),
        ("delete", f"/api/v1/assistant/conversations/{conv_id}"),
    ):
        resp = getattr(client, method)(
            url,
            headers=bob_headers,
            **({"json": {"title": "劫持"}} if method == "patch" else {}),
        )
        assert resp.status_code == 403, (method, resp.text)
        assert resp.json()["error"]["code"] == "ACL_DENIED"

    denied = _audits(action="ai:use", result="denied")
    assert any(a.target_id == str(conv_id) for a in denied)
    assert all(a.actor_id != alice for a in denied)


def test_chat_stream_mock_sequence_and_persistence(auth_env, client):
    """SSE 冒烟：meta → delta* → done；user/assistant 两条消息落库，会话自动命名。"""
    _create_user()
    headers = _token(client)

    events = _chat(client, headers, {"query": "帮我分析一下最近的工作节奏"})
    kinds = [k for k, _ in events]
    assert kinds[0] == "meta"
    assert kinds[-1] == "done"
    assert "delta" in kinds
    assert "error" not in kinds

    meta = events[0][1]
    assert meta["source"] == "mock"  # 无 key 环境冒烟确定性
    conv_id, message_id = meta["conversation_id"], meta["message_id"]

    with session_scope() as session:
        conv = session.get(Conversation, conv_id)
        assert conv.title == "帮我分析一下最近的工作节奏"
        messages = (
            session.execute(
                select(AssistantMessage)
                .where(AssistantMessage.conversation_id == conv_id)
                .order_by(AssistantMessage.id)
            )
            .scalars()
            .all()
        )
        assert [m.role for m in messages] == ["user", "assistant"]
        assert messages[0].content == "帮我分析一下最近的工作节奏"
        assert messages[1].content
        assert messages[1].source == "mock"
        assert conv.last_message_at is not None

    detail = client.get(f"/api/v1/assistant/conversations/{conv_id}", headers=headers)
    assert detail.status_code == 200
    data = detail.json()["data"]
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert data["messages"][1]["id"] == message_id

    # 第二轮带 conversation_id：消息追加，不再新建会话
    events2 = _chat(client, headers, {"conversation_id": conv_id, "query": "再说具体一点"})
    assert events2[0][1]["conversation_id"] == conv_id
    with session_scope() as session:
        count = len(
            session.execute(
                select(AssistantMessage).where(AssistantMessage.conversation_id == conv_id)
            ).scalars().all()
        )
        assert count == 4


def test_tool_create_task_propose_confirm_idempotent(auth_env, client):
    """工具两段式主链路：propose → confirm 执行建任务 → 重复 confirm 幂等；全程留痕。"""
    owner = _create_user()
    headers = _token(client)

    events = _chat(client, headers, {"query": "建任务：写周报总结"})
    tool_events = [d for k, d in events if k == "tool_call"]
    assert len(tool_events) == 1
    tool = tool_events[0]
    assert tool["name"] == "create_task"
    assert tool["args"]["title"] == "写周报总结"
    assert _tool_status(tool["tool_call_id"])[0] == "proposed"

    confirmed = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers
    )
    assert confirmed.status_code == 200, confirmed.text
    payload = confirmed.json()["data"]
    assert payload["tool_status"] == "executed"
    task_id = payload["result"]["task_id"]

    with session_scope() as session:
        task = session.get(Task, task_id)
        assert task is not None and task.owner_id == owner and task.title == "写周报总结"

    # 幂等：重复确认拿到同一结果，不产生第二个任务
    again = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers
    )
    assert again.status_code == 200
    assert again.json()["data"]["result"]["task_id"] == task_id
    with session_scope() as session:
        titles = [
            t.title for t in session.execute(select(Task).where(Task.owner_id == owner)).scalars()
        ]
        assert titles.count("写周报总结") == 1

    # 留痕：propose + confirm 各一条 ai.tool.create_task
    audits = _audits(action="ai.tool.create_task")
    assert len(audits) >= 2
    assert {a.result for a in audits} == {"ok"}
    assert all(a.target_type == "tool_call" for a in audits)
    assert all(a.target_id == tool["tool_call_id"] for a in audits)


def test_tool_reject_then_confirm_conflict(auth_env, client):
    """reject → rejected（幂等）；之后 confirm 409，不执行副作用。"""
    owner = _create_user()
    headers = _token(client)

    tool = [d for k, d in _chat(client, headers, {"query": "建任务：不该存在的任务"}) if k == "tool_call"][0]
    rejected = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/reject",
        json={"reason": "不需要"},
        headers=headers,
    )
    assert rejected.status_code == 200
    assert rejected.json()["data"]["tool_status"] == "rejected"
    assert _tool_status(tool["tool_call_id"])[1]["reason"] == "不需要"

    # 重复 reject 幂等
    again = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/reject", headers=headers
    )
    assert again.status_code == 200

    conflict = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "TOOL_CALL_NOT_PENDING"

    with session_scope() as session:
        assert session.execute(select(Task).where(Task.owner_id == owner)).scalars().all() == []


def test_tool_expires_after_ttl(auth_env, client):
    """24h 未处理 → 惰性过期；过期后 confirm 409。"""
    _create_user()
    headers = _token(client)

    tool = [d for k, d in _chat(client, headers, {"query": "建任务：过期任务"}) if k == "tool_call"][0]
    with session_scope() as session:
        row = session.execute(
            select(AssistantMessage).where(
                AssistantMessage.tool_call_id == tool["tool_call_id"]
            )
        ).scalar_one()
        row.created_at = datetime.utcnow() - timedelta(hours=25)

    expired = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers
    )
    assert expired.status_code == 200
    assert expired.json()["data"]["tool_status"] == "expired"
    assert _tool_status(tool["tool_call_id"])[0] == "expired"

    conflict = client.post(
        f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers
    )
    assert conflict.status_code == 409


def test_tool_permission_denied_marks_rejected(auth_env, client):
    """工具越权（boss 无 review:write）：403 + rejected + denied 审计。"""
    _create_user(username="boss1", role="boss")
    headers = _token(client, "boss1")

    events = _chat(client, headers, {"query": "帮我写复盘"})
    tool = [d for k, d in events if k == "tool_call"][0]
    assert tool["name"] == "write_review_draft"

    resp = client.post(f"/api/v1/assistant/tool-calls/{tool['tool_call_id']}/confirm", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACL_DENIED"
    status, result = _tool_status(tool["tool_call_id"])
    assert status == "rejected"
    assert "denied_reason" in result

    denied = _audits(action="review:write", result="denied")
    assert any(a.target_id == tool["tool_call_id"] for a in denied)


def test_rag_private_document_never_retrieved(auth_env, client):
    """RAG 隐私：他人 draft 文档不进检索，published 文档进（refs 只含后者）。"""
    _create_user(username="alice")
    bob = _create_user(username="bob")
    headers = _token(client, "alice")

    with UnitOfWork() as uow:
        draft = Document(title="量子计算草稿", body="量子计算 内部草稿 不可外泄", status="draft", owner_id=bob)
        published = Document(
            title="量子计算公开文",
            body="量子计算 公开文章 可检索",
            status="published",
            owner_id=bob,
        )
        uow.session.add(draft)
        uow.session.add(published)
        uow.session.flush()
        search_service.index_row(uow, "document", draft)
        search_service.index_row(uow, "document", published)
        draft_id, published_id = int(draft.id), int(published.id)

    events = _chat(client, headers, {"query": "量子计算", "use_rag": True})
    done = [d for k, d in events if k == "done"][-1]
    refs = done.get("refs") or []
    ref_ids = {r["id"] for r in refs}
    assert published_id in ref_ids
    assert draft_id not in ref_ids


def test_ai_endpoints_switch_to_tasks_source(auth_env, client):
    """存量 /ai/* 数据源切新口径：任务驱动，响应结构不变。"""
    _create_user()
    headers = _token(client)

    created = client.post("/api/v1/tasks", json={"title": "写周报", "client_uuid": "ai-src-1"}, headers=headers)
    assert created.status_code == 201

    briefing = client.get("/api/v1/ai/briefing", headers=headers)
    assert briefing.status_code == 200
    # 存量契约：响应为裸模型（无 data 包裹），结构不变
    assert briefing.json()["content"]
    assert briefing.json()["source"] == "mock"

    report = client.post("/api/v1/ai/report", json={"range": "day"}, headers=headers)
    assert report.status_code == 200
    assert "写周报" in report.json()["markdown"]

    chat = client.post("/api/v1/ai/chat", json={"query": "我今天做了什么"}, headers=headers)
    assert chat.status_code == 200
    assert chat.json()["reply"]
    assert chat.json()["source"] == "mock"


def test_jobs_skeleton_idempotent(db):
    """作业幂等：同日同名幂等（app_settings 标记）；C 批起作业体为真实实现（done）。"""
    day = date(2026, 12, 9)
    first = jobs.run("overdue_alerts", day)
    assert first["status"] == "done"  # M4b-A 骨架期是 skipped，C 批换成真实作业体

    again = jobs.run("overdue_alerts", day)
    assert again["status"] == "already_done"

    forced = jobs.run("overdue_alerts", day, force=True)
    assert forced["status"] == "done"

    # 标记真实落在 app_settings（键口径 job_done:<name>:<date>）
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        value = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'job_done:overdue_alerts:2026-12-09'"
        ).fetchone()
    finally:
        conn.close()
    assert value is not None and value[0] in (1, "1", True, "true")