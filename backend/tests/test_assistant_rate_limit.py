"""TD-43：AI 工具调用频控（每会话提议窗口 / 每用户执行窗口）。

口径（AI助手与数据管理 §4.3）：
- propose：窗口内每会话上限，超额降级普通对话（正文附提示）+ `ai.tool.rate_limited`
  denied 审计（target=conversation）；
- confirm：窗口内每用户执行上限，超额 429 `TOOL_RATE_LIMITED`，工具**保持 proposed**
  （稍后可重试），审计 `ai.tool.<name>` denied（detail=rate_limited）；
- 幂等重放 / expired / rejected 不占执行额度（只有 CAS proposed→executed 才计）；
- 计数账本 = assistant_messages 本身；窗口滚动，滑出即回补额度；
- 任一 limit <= 0 或窗口 <= 0 关闭对应频控（.env.example 对账由 test_config_parity 覆盖）。
"""

import json
from datetime import timedelta

from sqlalchemy import func, select, update

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import AssistantMessage, AuditLog, Task, User
from app.db.models.base import now_utc

PASSWORD = "Passw0rd-123"


def _create_user(username="alice"):
    with session_scope() as session:
        user = User(
            username=username,
            display_name=username.title(),
            role="member",
            password_hash=security.hash_password(PASSWORD),
        )
        session.add(user)
        session.flush()
        return int(user.id)


def _token(client, username="alice"):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD, "device_name": "pytest"},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def _parse_sse(text: str) -> list:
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


def _chat(client, headers, query, conversation_id=None) -> list:
    payload = {"query": query}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    resp = client.post("/api/v1/assistant/chat/stream", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return _parse_sse(resp.text)


def _limits(monkeypatch, *, propose=20, execute=10, window=60):
    """在 settings 单例上改频控三键（get_settings 已 lru_cache，改实例即生效）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_tool_propose_limit", propose)
    monkeypatch.setattr(settings, "ai_tool_execute_limit", execute)
    monkeypatch.setattr(settings, "ai_tool_rate_window_min", window)


def _meta(events) -> dict:
    return next(d for e, d in events if e == "meta")


def _tool_calls(events) -> list:
    return [d for e, d in events if e == "tool_call"]


def _tool_status(tool_call_id: str) -> str:
    with session_scope() as session:
        row = session.execute(
            select(AssistantMessage).where(AssistantMessage.tool_call_id == tool_call_id)
        ).scalar_one()
        return row.tool_status


def test_propose_window_limit_downgrades_to_plain_chat(auth_env, client, monkeypatch):
    """每会话提议窗口：第 N+1 条不再出 tool_call，降级普通对话并留 rate_limited 审计。"""
    _create_user()
    headers = _token(client)
    _limits(monkeypatch, propose=2)

    first = _chat(client, headers, "帮我新建任务 频控甲")
    conv_id = _meta(first)["conversation_id"]
    assert len(_tool_calls(first)) == 1

    second = _chat(client, headers, "帮我新建任务 频控乙", conversation_id=conv_id)
    assert len(_tool_calls(second)) == 1

    third = _chat(client, headers, "帮我新建任务 频控丙", conversation_id=conv_id)
    assert _tool_calls(third) == []
    reply_text = "".join(d.get("text", "") for e, d in third if e == "delta")
    assert "频率上限" in reply_text

    with session_scope() as session:
        proposals = session.execute(
            select(AssistantMessage).where(
                AssistantMessage.conversation_id == conv_id,
                AssistantMessage.tool_call_id.is_not(None),
            )
        ).scalars().all()
        assert len(proposals) == 2
        audit_row = session.execute(
            select(AuditLog).where(AuditLog.action == "ai.tool.rate_limited")
        ).scalar_one()
        assert audit_row.result == "denied"
        assert audit_row.target_type == "conversation"
        assert audit_row.target_id == str(conv_id)


def test_confirm_window_limit_per_user(auth_env, client, monkeypatch):
    """每用户执行窗口：超额 confirm 回 429 且不执行；工具保持 proposed 可稍后重试。"""
    _create_user()
    headers = _token(client)
    _limits(monkeypatch, propose=10, execute=2)

    ids = []
    conv_id = None
    for i in range(3):
        events = _chat(client, headers, f"帮我新建任务 限额{i}", conversation_id=conv_id)
        if conv_id is None:
            conv_id = _meta(events)["conversation_id"]
        ids.append(_tool_calls(events)[0]["tool_call_id"])

    for tool_id in ids[:2]:
        resp = client.post(
            f"/api/v1/assistant/tool-calls/{tool_id}/confirm", headers=headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["tool_status"] == "executed"

    blocked = client.post(f"/api/v1/assistant/tool-calls/{ids[2]}/confirm", headers=headers)
    assert blocked.status_code == 429, blocked.text
    body = blocked.json()
    assert body["error"]["code"] == "TOOL_RATE_LIMITED"
    assert body["error"]["details"]["limit"] == 2

    # 不执行、不落任务；工具保持 proposed（稍后可重试）
    assert _tool_status(ids[2]) == "proposed"
    with session_scope() as session:
        assert session.execute(select(func.count(Task.id))).scalar() == 2
        denied = session.execute(
            select(AuditLog).where(
                AuditLog.action == "ai.tool.create_task", AuditLog.result == "denied"
            )
        ).scalars().all()
        assert len(denied) == 1
        assert "rate_limited" in (denied[0].detail or "")


def test_confirm_replay_does_not_consume_quota(auth_env, client, monkeypatch):
    """幂等重放（已 executed 再 confirm）不占执行额度：A 执行 + A 重放后 B 仍可执行。"""
    _create_user()
    headers = _token(client)
    _limits(monkeypatch, propose=10, execute=2)

    ids = []
    conv_id = None
    for i in range(3):
        events = _chat(client, headers, f"帮我新建任务 重放{i}", conversation_id=conv_id)
        if conv_id is None:
            conv_id = _meta(events)["conversation_id"]
        ids.append(_tool_calls(events)[0]["tool_call_id"])

    a, b, c = ids
    assert client.post(f"/api/v1/assistant/tool-calls/{a}/confirm", headers=headers).status_code == 200
    replay = client.post(f"/api/v1/assistant/tool-calls/{a}/confirm", headers=headers)
    assert replay.status_code == 200
    assert replay.json()["data"]["tool_status"] == "executed"

    # 若重放占了额度，这里会是 429（limit=2）
    assert client.post(f"/api/v1/assistant/tool-calls/{b}/confirm", headers=headers).status_code == 200
    assert client.post(f"/api/v1/assistant/tool-calls/{c}/confirm", headers=headers).status_code == 429
    assert _tool_status(c) == "proposed"


def test_execute_window_rolls_over(auth_env, client, monkeypatch):
    """滚动窗口：已执行行滑出窗口后额度回补（回拨 updated_at 模拟 2 小时前执行）。"""
    _create_user()
    headers = _token(client)
    _limits(monkeypatch, propose=10, execute=1)

    ids = []
    conv_id = None
    for i in range(2):
        events = _chat(client, headers, f"帮我新建任务 回补{i}", conversation_id=conv_id)
        if conv_id is None:
            conv_id = _meta(events)["conversation_id"]
        ids.append(_tool_calls(events)[0]["tool_call_id"])

    a, b = ids
    assert client.post(f"/api/v1/assistant/tool-calls/{a}/confirm", headers=headers).status_code == 200
    assert client.post(f"/api/v1/assistant/tool-calls/{b}/confirm", headers=headers).status_code == 429

    with session_scope() as session:
        session.execute(
            update(AssistantMessage)
            .where(AssistantMessage.tool_status == "executed")
            .values(updated_at=now_utc() - timedelta(hours=2))
        )

    assert client.post(f"/api/v1/assistant/tool-calls/{b}/confirm", headers=headers).status_code == 200
    assert _tool_status(b) == "executed"


def test_zero_limits_disable_rate_control(auth_env, client, monkeypatch):
    """limit<=0 = 关闭频控：提议不抑制、执行不拦截（逃生开关）。"""
    _create_user()
    headers = _token(client)
    _limits(monkeypatch, propose=0, execute=0)

    ids = []
    conv_id = None
    for i in range(3):
        events = _chat(client, headers, f"帮我新建任务 关闭{i}", conversation_id=conv_id)
        if conv_id is None:
            conv_id = _meta(events)["conversation_id"]
        assert len(_tool_calls(events)) == 1
        ids.append(_tool_calls(events)[0]["tool_call_id"])

    for tool_id in ids:
        resp = client.post(
            f"/api/v1/assistant/tool-calls/{tool_id}/confirm", headers=headers
        )
        assert resp.status_code == 200, resp.text