"""登录 / 刷新 / 登出回归（M4a 第 1 步，权限矩阵 §2.1 / §五）。

锁定四条不变量（对应 M-13 / M-14 / M-15 与 §2.1 决策表）：
1) 失败计数必须落库——5 次连续失败即锁定，锁定期内正确密码同样拒绝；
2) refresh 轮换：旧令牌立即撤销；已撤销令牌再用 = 重放 → 撤销该用户**全部**会话 + 审计；
3) must_change_password 用户登录成功但业务 API 一律 403（/auth/* 链路放行）；
4) 开关语义：AUTH_ENABLED=false 时 /auth 三路由 403 且业务 API 零变化；
   true 时业务 API 必须带 Bearer JWT，且改密（ver 变化）后旧 token 立即失效。

审计断言只查 audit_logs 的 (action, result) 两字段——「越权/失败必留痕」是 M4 验收原文。
"""
import hashlib
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import AuditLog, RefreshToken, User
from app.db.models.base import now_utc

PASSWORD = "Passw0rd-123"
JWT_SECRET = "test-secret-for-auth-tests"


@pytest.fixture
def auth_env(monkeypatch, db_file):
    """切到真实登录形态；用例结束清缓存让 monkeypatch 恢复的环境变量重新生效。"""
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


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


def _login(client, username="alice", password=PASSWORD, device_name="pytest"):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "device_name": device_name},
    )


def _audits(action=None, result=None):
    with session_scope() as session:
        stmt = select(AuditLog)
        if action is not None:
            stmt = stmt.where(AuditLog.action == action)
        if result is not None:
            stmt = stmt.where(AuditLog.result == result)
        return session.execute(stmt).scalars().all()


def _token_rows():
    with session_scope() as session:
        return session.execute(select(RefreshToken)).scalars().all()


def test_auth_disabled_endpoints_403(client):
    """默认单机形态：三条路由统一 403 AUTH_DISABLED（开关是唯一判据）。"""
    for path, body in (
        ("/api/v1/auth/login", {"username": "alice", "password": PASSWORD}),
        ("/api/v1/auth/refresh", {"refresh_token": "x" * 32}),
        ("/api/v1/auth/logout", {"refresh_token": "x" * 32}),
    ):
        resp = client.post(path, json=body)
        assert resp.status_code == 403, path
        assert resp.json()["error"]["code"] == "AUTH_DISABLED", path


def test_auth_disabled_business_api_unaffected(client):
    """回归：开关关闭时业务 API 零变化（单机形态连 Bearer 都不需要）。"""
    resp = client.get("/api/v1/overview")
    assert resp.status_code == 200


def test_login_success_issues_tokens(auth_env, client):
    uid = _create_user()
    resp = _login(client)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 30 * 60
    assert data["user"] == {
        "id": uid,
        "username": "alice",
        "display_name": "Alice",
        "role": "member",
        "must_change_password": False,
    }
    assert data["access_token"].count(".") == 2  # JWT 三段

    # 服务端只存 sha256，不存明文；设备名落库；登审计 ok
    rows = _token_rows()
    assert len(rows) == 1
    assert rows[0].token_hash == hashlib.sha256(data["refresh_token"].encode()).hexdigest()
    assert rows[0].device_name == "pytest"
    assert rows[0].revoked_at is None
    with session_scope() as session:
        assert session.get(User, uid).last_login_at is not None
    assert len(_audits("auth.login", "ok")) == 1


def test_login_wrong_password_401_and_audit(auth_env, client):
    uid = _create_user()
    resp = _login(client, password="wrong-password")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTH_INVALID_CREDENTIALS"
    with session_scope() as session:
        assert session.get(User, uid).failed_count == 1
    denied = _audits("auth.login", "denied")
    assert len(denied) == 1 and denied[0].actor_id == uid


def test_login_locks_after_fail_limit(auth_env, client):
    """M-13：连续 5 次失败 → 锁定；锁定期内**正确密码也拒绝**。"""
    uid = _create_user()
    for _ in range(5):
        assert _login(client, password="wrong-password").status_code == 401
    with session_scope() as session:
        user = session.get(User, uid)
        assert user.failed_count == 5
        assert user.locked_until is not None
    locked = _login(client)  # 正确密码
    assert locked.status_code == 401
    assert locked.json()["error"]["code"] == "AUTH_ACCOUNT_LOCKED"
    assert any("锁定" in (a.detail or "") for a in _audits("auth.login", "denied"))


def test_locked_window_expiry_allows_login(auth_env, client):
    """锁定到期后正确密码放行（只测窗口过期，不等真 15 分钟）。"""
    uid = _create_user()
    with session_scope() as session:
        session.execute(
            update(User).where(User.id == uid).values(
                failed_count=5, locked_until=now_utc() - timedelta(minutes=1)
            )
        )
    assert _login(client).status_code == 200


def test_login_inactive_and_virtual_rejected(auth_env, client):
    _create_user(username="gone", is_active=False)
    resp = _login(client, username="gone")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTH_ACCOUNT_INACTIVE"

    _create_user(username="local", password=PASSWORD, is_virtual=True)
    assert _login(client, username="local").status_code == 401

    assert _login(client, username="nobody").status_code == 401


def test_refresh_rotates_and_replay_revokes_all(auth_env, client):
    """M-14：refresh 即轮换；旧令牌再用 → 401 重放 + 该用户全部会话撤销 + 审计。"""
    _create_user()
    first = _login(client).json()["data"]
    rotated = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert rotated.status_code == 200
    second = rotated.json()["data"]
    assert second["refresh_token"] != first["refresh_token"]

    replay = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "AUTH_REFRESH_REPLAY"
    rows = _token_rows()
    assert rows and all(row.revoked_at is not None for row in rows), "重放后必须全部撤销"
    assert len(_audits("auth.refresh_replay", "denied")) == 1


def test_refresh_expired_and_unknown_rejected(auth_env, client):
    _create_user()
    data = _login(client).json()["data"]
    with session_scope() as session:
        session.execute(update(RefreshToken).values(expires_at=now_utc()))
    expired = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    )
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "AUTH_TOKEN_EXPIRED"

    unknown = client.post("/api/v1/auth/refresh", json={"refresh_token": "y" * 32})
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "AUTH_TOKEN_INVALID"


def test_logout_revokes_and_is_idempotent(auth_env, client):
    _create_user()
    data = _login(client).json()["data"]
    first = client.post("/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]})
    assert first.status_code == 200
    assert first.json()["data"]["revoked"] is True
    assert _token_rows()[0].revoked_at is not None
    assert len(_audits("auth.logout", "ok")) == 1

    again = client.post("/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]})
    assert again.status_code == 200
    assert again.json()["data"]["revoked"] is False


def test_business_api_requires_bearer_when_auth_enabled(auth_env, client):
    _create_user()
    assert client.get("/api/v1/overview").status_code == 401

    token = _login(client).json()["data"]["access_token"]
    resp = client.get("/api/v1/overview", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["data"] is not None  # 鉴权依赖已写入上下文，业务读得到本人数据

    # 篡改签名 → 401
    tampered = token[:-4] + "AAAA"
    assert (
        client.get("/api/v1/overview", headers={"Authorization": f"Bearer {tampered}"}).status_code
        == 401
    )


def test_must_change_password_blocks_business_api(auth_env, client):
    """M-15：首登不改密 → 业务 403；/auth 刷新链路放行（改密工具上线前也不至于死锁）。"""
    _create_user(must_change_password=True)
    data = _login(client).json()["data"]
    assert data["user"]["must_change_password"] is True

    blocked = client.get(
        "/api/v1/overview", headers={"Authorization": f"Bearer {data['access_token']}"}
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "AUTH_PASSWORD_CHANGE_REQUIRED"

    rotated = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    )
    assert rotated.status_code == 200


def test_password_change_invalidates_old_token(auth_env, client):
    """ver 机制：改密（password_hash 变化）后，旧 access token 立即 401。"""
    uid = _create_user()
    token = _login(client).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/overview", headers=headers).status_code == 200

    with session_scope() as session:
        session.execute(
            update(User)
            .where(User.id == uid)
            .values(password_hash=security.hash_password("NewPass-4567"))
        )
    relogin = client.get("/api/v1/overview", headers=headers)
    assert relogin.status_code == 401
    assert relogin.json()["error"]["code"] == "AUTH_TOKEN_INVALID"