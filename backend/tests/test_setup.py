"""首位超级管理员引导回归（M4a，权限矩阵 §2.4 / §3.5）。

锁定的不变量：
1) 探测：auth_enabled=false 或库中已有非虚拟用户 → needs_bootstrap=false；
2) 一次性：仅「开启登录 + 无非虚拟用户」时可创建，重复调用 409；
3) 创建即超管：role=super_admin、must_change_password=false、直接签发会话；
4) 密码细则与改密同源（≥pwd_min_len、不得与用户名相同）；
5) 创建后可用既有幂等端点 /admin/adopt-local-data 接管 local 历史数据
   （§2.4 第 2 步，前端引导不重复造迁移逻辑）；
6) 审计 user.bootstrap_superadmin 留痕（§2.3 危险操作）。
"""
from sqlalchemy import select

from app.core import security
from app.db.engine import session_scope
from app.db.models import AuditLog, RefreshToken, Task, User

PASSWORD = "RootPass-1234"


def _status(client):
    resp = client.get("/api/v1/setup/status")
    assert resp.status_code == 200
    return resp.json()["data"]


def _bootstrap(client, username="root", password=PASSWORD, **extra):
    return client.post(
        "/api/v1/setup/superadmin",
        json={"username": username, "password": password, **extra},
    )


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


def _audits(action=None, result=None):
    with session_scope() as session:
        stmt = select(AuditLog)
        if action is not None:
            stmt = stmt.where(AuditLog.action == action)
        if result is not None:
            stmt = stmt.where(AuditLog.result == result)
        return list(session.execute(stmt).scalars())


def test_setup_status_disabled(client):
    """单机形态（默认关闭）：needs_bootstrap 恒 false，且不因开关关闭而 403。"""
    assert _status(client) == {"auth_enabled": False, "needs_bootstrap": False}


def test_setup_status_needs_bootstrap(auth_env, client):
    """开启登录 + 空库（只有可选的虚拟 local）→ 需要引导。"""
    assert _status(client) == {"auth_enabled": True, "needs_bootstrap": True}


def test_setup_status_false_when_user_exists(auth_env, client):
    """库中一旦存在非虚拟用户（哪怕不是超管），引导入口即关闭。"""
    _create_user()
    assert _status(client) == {"auth_enabled": True, "needs_bootstrap": False}


def test_setup_disabled_endpoint_403(client):
    """开关关闭时创建端点 403 AUTH_DISABLED（引导只属于登录形态）。"""
    resp = _bootstrap(client)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "AUTH_DISABLED"


def test_setup_create_superadmin_full_flow(auth_env, client):
    """创建成功：超管会话即签发、首登改密标记为假、业务 API 可用、审计留痕。"""
    resp = _bootstrap(client, display_name="超级管理员")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["token_type"] == "bearer"
    assert data["user"]["username"] == "root"
    assert data["user"]["display_name"] == "超级管理员"
    assert data["user"]["role"] == "super_admin"
    assert data["user"]["must_change_password"] is False
    assert data["access_token"].count(".") == 2  # JWT 三段

    # 创建即登录：返回的 access token 直接可达业务 API
    overview = client.get(
        "/api/v1/overview",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert overview.status_code == 200

    # 探测翻面 + 库内事实 + refresh 只存哈希（明文只在响应里）
    assert _status(client) == {"auth_enabled": True, "needs_bootstrap": False}
    with session_scope() as session:
        user = session.execute(select(User).where(User.username == "root")).scalar_one()
        assert user.role == "super_admin"
        assert user.is_virtual is False
        assert user.is_active is True
        assert security.verify_password(PASSWORD, user.password_hash)
        token_rows = session.execute(select(RefreshToken)).scalars().all()
        assert len(token_rows) == 1 and token_rows[0].revoked_at is None
    audits = _audits("user.bootstrap_superadmin", "ok")
    assert len(audits) == 1
    assert audits[0].actor_id == data["user"]["id"]
    assert data["user"]["username"] in (audits[0].detail or "")

    # 本人设定的密码可用：按常规登录再走一遍
    login = client.post(
        "/api/v1/auth/login", json={"username": "root", "password": PASSWORD}
    )
    assert login.status_code == 200


def test_setup_second_call_rejected(auth_env, client):
    """一次性：已有非虚拟用户后换用户名再调 → 409 SETUP_ALREADY_DONE，且不落库。"""
    assert _bootstrap(client).status_code == 200
    again = _bootstrap(client, username="other-root")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "SETUP_ALREADY_DONE"
    with session_scope() as session:
        assert (
            session.execute(select(User.id).where(User.username == "other-root")).first()
            is None
        )


def test_setup_weak_password_rejected(auth_env, client):
    """密码细则与改密同源：过短 / 与用户名相同 → 422，且引导状态不变。"""
    short = _bootstrap(client, password="short")
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "AUTH_WEAK_PASSWORD"
    same = _bootstrap(client, username="abcdefghij", password="abcdefghij")
    assert same.status_code == 422
    assert same.json()["error"]["code"] == "AUTH_WEAK_PASSWORD"
    assert _status(client)["needs_bootstrap"] is True


def test_setup_username_local_reserved(auth_env, client):
    """local 是 M0–M3 历史数据锚点（§2.4），不能被首位超管占用。"""
    resp = _bootstrap(client, username="local")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CONFLICT"


def test_setup_adopt_local_after_bootstrap(auth_env, client):
    """§2.4 第 2/3 步：创建后用既有幂等端点接管 local 历史数据。"""
    local_id = _create_user(username="local", role="super_admin", is_virtual=True)
    with session_scope() as session:
        session.add_all(
            [
                Task(title="历史任务-1", owner_id=local_id),
                Task(title="历史任务-2", owner_id=local_id),
            ]
        )

    data = _bootstrap(client).json()["data"]
    headers = {"Authorization": f"Bearer {data['access_token']}"}

    adopted = client.post("/api/v1/admin/adopt-local-data", headers=headers)
    assert adopted.status_code == 200
    body = adopted.json()["data"]
    assert body["local_user_id"] == local_id
    assert body["moved"] == 2 and body["tables"]["tasks"] == 2

    with session_scope() as session:
        assert session.get(User, local_id).is_active is False  # 退役但保留行
        owners = {
            row.owner_id
            for row in session.execute(
                select(Task).where(Task.title.in_(["历史任务-1", "历史任务-2"]))
            ).scalars()
        }
        assert owners == {data["user"]["id"]}

    # 幂等：再次调用 0 行（数据管理页可重复执行，不是一次性脚本）
    again = client.post("/api/v1/admin/adopt-local-data", headers=headers)
    assert again.status_code == 200
    assert again.json()["data"]["moved"] == 0