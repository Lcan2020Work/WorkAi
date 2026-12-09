"""M4b-E 个人中心 / 设置补齐用例（AI助手与数据管理 §七 / §八）。

验收口径（§十）：
- 档案 PATCH 白名单：username / role 出现即 422（extra=forbid），成功写 `profile.update`；
- 偏好 roundtrip：users.ext 三键，**登录令牌即带 preferences**（前端默认首屏消费点）；
- 用量= 本人行数切片（他人行不计入，不新造聚合）；
- `GET /settings/ai`：member denied（403 + 审计）、admin 200，掩码只露尾 4 位；
- `GET/PUT /settings/notify`：权限分层、roundtrip、审计 `settings.notify`、
  jobs 到点时刻同源（notify_schedule.job_times 立即反映新值）。
"""

from datetime import time

from sqlalchemy import select

from app.core import security
from app.db.engine import session_scope
from app.db.models import AuditLog, Task, User
from app.services import notify_schedule

PASSWORD = "Passw0rd-123"


def _create_user(username="alice", role="member", password=PASSWORD, **overrides) -> int:
    with session_scope() as session:
        user = User(
            username=username,
            display_name=username.title(),
            role=role,
            password_hash=security.hash_password(password) if password else None,
            **overrides,
        )
        session.add(user)
        session.flush()
        return int(user.id)


def _login(client, username="alice", password=PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "device_name": "pytest"},
    )


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _audits(*, result=None, action=None):
    with session_scope() as session:
        stmt = select(AuditLog).order_by(AuditLog.id)
        if result:
            stmt = stmt.where(AuditLog.result == result)
        if action:
            stmt = stmt.where(AuditLog.action == action)
        return list(session.execute(stmt).scalars())


def test_me_requires_login(auth_env, client):
    """开启鉴权后 /me/* 无凭据 → 401（登录即可，但仍必须登录）。"""
    assert client.get("/api/v1/me/profile").status_code == 401
    assert client.get("/api/v1/me/preferences").status_code == 401
    assert client.get("/api/v1/me/usage").status_code == 401


def test_me_profile_whitelist_and_audit(auth_env, client):
    """档案：可读面 + 自助字段白名单（username/role 422）+ profile.update 审计。"""
    _create_user(username="e_alice", role="member", job_title="工程师")
    headers = _bearer(_login(client, "e_alice").json()["data"]["access_token"])

    got = client.get("/api/v1/me/profile", headers=headers)
    assert got.status_code == 200
    data = got.json()["data"]
    assert data["username"] == "e_alice"
    assert data["role"] == "member"
    assert data["job_title"] == "工程师"
    assert data["primary_group_name"] == ""

    patched = client.patch(
        "/api/v1/me/profile",
        json={"display_name": "艾丽丝", "phone": "13800000000"},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["display_name"] == "艾丽丝"
    assert patched.json()["data"]["phone"] == "13800000000"

    # 不可自助修改的字段：extra=forbid → 422（静默忽略会让前端以为改成功了）
    bad_username = client.patch("/api/v1/me/profile", json={"username": "hacker"}, headers=headers)
    bad_role = client.patch("/api/v1/me/profile", json={"role": "admin"}, headers=headers)
    assert bad_username.status_code == 422
    assert bad_role.status_code == 422

    rows = _audits(action="profile.update", result="ok")
    assert len(rows) == 1
    assert rows[0].actor_name == "e_alice"


def test_me_preferences_roundtrip_and_login_payload(auth_env, client):
    """偏好：users.ext 三键 roundtrip；登录令牌 preferences 首次为默认、改后即反映。"""
    _create_user(username="e_pref")
    first = _login(client, "e_pref").json()["data"]
    assert first["user"]["preferences"] == {
        "default_page": "/overview",
        "card_order": [],
        "reminder_time": "09:30",
    }
    headers = _bearer(first["access_token"])

    saved = client.put(
        "/api/v1/me/preferences",
        json={
            "default_page": "/tasks/today",
            "card_order": ["today", "overdue"],
            "reminder_time": "08:15",
        },
        headers=headers,
    )
    assert saved.status_code == 200
    assert saved.json()["data"]["default_page"] == "/tasks/today"

    reread = client.get("/api/v1/me/preferences", headers=headers).json()["data"]
    assert reread["card_order"] == ["today", "overdue"]
    assert reread["reminder_time"] == "08:15"

    # 重新登录：令牌里的 preferences 立即反映（前端默认首屏的消费点）
    relogin = _login(client, "e_pref").json()["data"]
    assert relogin["user"]["preferences"]["default_page"] == "/tasks/today"

    # 白名单之外的页面 / 非法时间 → 422
    bad_page = client.put(
        "/api/v1/me/preferences",
        json={"default_page": "/insights", "card_order": [], "reminder_time": "08:15"},
        headers=headers,
    )
    bad_time = client.put(
        "/api/v1/me/preferences",
        json={"default_page": "/overview", "card_order": [], "reminder_time": "25:00"},
        headers=headers,
    )
    assert bad_page.status_code == 422
    assert bad_time.status_code == 422


def test_me_usage_counts_self_only(auth_env, client):
    """用量：8 表本人行数切片，他人行不计入。"""
    alice = _create_user(username="e_usage_alice")
    bob = _create_user(username="e_usage_bob")
    with session_scope() as session:
        session.add_all(
            [
                Task(title="a1", owner_id=alice),
                Task(title="a2", owner_id=alice),
                Task(title="b1", owner_id=bob),
            ]
        )

    headers = _bearer(_login(client, "e_usage_alice").json()["data"]["access_token"])
    data = client.get("/api/v1/me/usage", headers=headers).json()["data"]
    assert data["tasks"] == 2
    assert data["documents"] == 0
    assert set(data) == {
        "tasks",
        "time_entries",
        "captures",
        "materials",
        "events",
        "reviews",
        "documents",
        "experiences",
    }


def test_settings_ai_mask_and_permission(auth_env, client, monkeypatch):
    """AI provider：member 403 + denied 审计；admin 200，掩码只露尾 4 位。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test-1234567890abcd")

    _create_user(username="e_ai_member", role="member")
    _create_user(username="e_ai_admin", role="admin")
    member_headers = _bearer(_login(client, "e_ai_member").json()["data"]["access_token"])
    admin_headers = _bearer(_login(client, "e_ai_admin").json()["data"]["access_token"])

    denied = client.get("/api/v1/settings/ai", headers=member_headers)
    assert denied.status_code == 403
    assert _audits(action="settings:read", result="denied")

    ok = client.get("/api/v1/settings/ai", headers=admin_headers)
    assert ok.status_code == 200
    data = ok.json()["data"]
    assert data["configured"] is True
    assert data["key_masked"] == "****abcd"
    assert "sk-test-1234567890abcd" not in ok.text


def test_settings_notify_roundtrip_audit_and_jobs(auth_env, client):
    """提醒时段：权限分层 + roundtrip + settings.notify 审计 + jobs 到点同源。"""
    assert notify_schedule.read() == {"overdue_at": "09:30", "review_reminder_at": "18:30"}

    _create_user(username="e_notify_member", role="member")
    _create_user(username="e_notify_admin", role="admin")
    member_headers = _bearer(_login(client, "e_notify_member").json()["data"]["access_token"])
    admin_headers = _bearer(_login(client, "e_notify_admin").json()["data"]["access_token"])

    assert client.get("/api/v1/settings/notify", headers=member_headers).status_code == 403

    got = client.get("/api/v1/settings/notify", headers=admin_headers)
    assert got.status_code == 200
    assert got.json()["data"] == {"overdue_at": "09:30", "review_reminder_at": "18:30"}

    put = client.put(
        "/api/v1/settings/notify",
        json={"overdue_at": "08:00", "review_reminder_at": "20:00"},
        headers=admin_headers,
    )
    assert put.status_code == 200
    assert put.json()["data"]["overdue_at"] == "08:00"

    # jobs 同源：keeper 每轮消费的到点时刻立即反映（§七「设置页改的 = keeper 用的」）
    times = notify_schedule.job_times()
    assert times["overdue_alerts"] == time(8, 0)
    assert times["review_reminder"] == time(20, 0)

    audits = _audits(action="settings.notify", result="ok")
    assert len(audits) == 1
    assert audits[0].actor_name == "e_notify_admin"

    bad = client.put(
        "/api/v1/settings/notify",
        json={"overdue_at": "24:61", "review_reminder_at": "18:30"},
        headers=admin_headers,
    )
    assert bad.status_code == 422