"""五角色权限矩阵用例（M4a 第 2 步建骨架，第 3/4 步逐步点亮）。

真跑：M-01、M-02、M-03、M-04、M-05、M-06、M-07、M-08、M-09、M-10、M-11、M-12、M-16（查询层
DATA_SCOPE 过滤 + 管理路由 / 角色范围 / local 接管 / 备份恢复 / 危险区均已落地；M-06 随 M3-A 复盘域点亮）。
M-13/14/15 的真用例在 `tests/test_auth.py`（避免双写），本文件 skip 占位。

审计口径（§5.1 尾注）：每条用例同时断言 `audit_logs(action, result, actor_id)`——
「越权必被拒 + 审计」是 M4 验收原文，缺审计即失败。
"""

import sqlite3
from datetime import date
from typing import Optional

import pytest
from sqlalchemy import select

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import (
    AuditLog,
    ChangeLog,
    Group,
    GroupMember,
    RefreshToken,
    Review,
    Task,
    User,
)

PASSWORD = "Passw0rd-123"
ROLES = ("member", "leader", "boss", "admin", "super_admin")

# M-12 口径：业务表行数必须前后一致；audit_logs 是追加型事实流，
# 登出本身要留痕（§2.3），单独断言 +1。
BUSINESS_TABLES = ("users", "groups", "group_members", "tasks", "change_log", "refresh_tokens")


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


def _token_rows():
    with session_scope() as session:
        return session.execute(select(RefreshToken)).scalars().all()


def _row_counts() -> dict[str, int]:
    """直接数库文件里的行（M-12 的「SQLite 行数」判据，绕过 ORM 会话缓存）。"""
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in BUSINESS_TABLES + ("audit_logs",)
        }
    finally:
        conn.close()


def _make_group(name: str, leader_id: Optional[int], member_ids: list[int]) -> int:
    """建组并同步两处绑定（§3.2）：groups.leader_id + group_members.role_in_group。"""
    with session_scope() as session:
        group = Group(name=name, leader_id=leader_id)
        session.add(group)
        session.flush()
        users = ([leader_id] if leader_id else []) + member_ids
        for uid in users:
            session.add(
                GroupMember(
                    group_id=group.id,
                    user_id=uid,
                    role_in_group="leader" if uid == leader_id else "member",
                )
            )
        for uid in users:
            user = session.get(User, uid)
            if user is not None:
                user.primary_group_id = group.id
        return int(group.id)


def _make_task(owner_id: int, title: str, client_uuid: Optional[str] = None) -> int:
    """绕过 API 直插任务：读侧用例只关心「库里存在谁的任务」。"""
    with session_scope() as session:
        task = Task(title=title, owner_id=owner_id, client_uuid=client_uuid)
        session.add(task)
        session.flush()
        return int(task.id)


def _audits(*, result: Optional[str] = None, action: Optional[str] = None):
    """审计断言口径（§5.1 尾注）：action + result + actor_id 三字段。"""
    with session_scope() as session:
        stmt = select(AuditLog).order_by(AuditLog.id)
        if result:
            stmt = stmt.where(AuditLog.result == result)
        if action:
            stmt = stmt.where(AuditLog.action == action)
        return list(session.execute(stmt).scalars())


def test_m01_five_roles_read_own_data(auth_env, client):
    """M-01：五角色各登录读写自有数据 → 200；他人数据按 §2.2 范围可见。"""
    owners = {}
    tokens = {}
    for role in ROLES:
        username = f"m01_{role}"
        owners[username] = _create_user(username=username, role=role)
        tokens[username] = _login(client, username).json()["data"]["access_token"]

    for role in ROLES:
        created = client.post(
            "/api/v1/tasks",
            json={"title": f"任务-{role}", "client_uuid": f"m01-{role}"},
            headers=_bearer(tokens[f"m01_{role}"]),
        )
        assert created.status_code == 201, role

    all_owner_ids = set(owners.values())
    for role in ROLES:
        headers = _bearer(tokens[f"m01_{role}"])
        listed = client.get("/api/v1/tasks", headers=headers)
        assert listed.status_code == 200, role
        rows = listed.json()["data"]
        # 自有数据必在
        assert any(item["title"] == f"任务-{role}" for item in rows), f"{role} 看不到自己的任务"
        if role in ("member", "leader"):
            # self / 无组 group 范围：只应看到自己
            assert {item["title"] for item in rows} == {f"任务-{role}"}
        else:
            # all 范围（boss/admin/super_admin）：可见全员，且每行归属真实（M-05 同口径）
            assert {item["owner_id"] for item in rows} == all_owner_ids

    # owner_id 过滤的唯一真源：落库的归属人必须与登录身份一致
    with session_scope() as session:
        for role in ROLES:
            task = session.execute(select(Task).where(Task.client_uuid == f"m01-{role}")).scalar_one()
            assert task.owner_id == owners[f"m01_{role}"], role


def test_m12_logout_keeps_local_data(auth_env, client):
    """M-12：退出登录只撤销令牌；业务表行数与 change_log 游标前后一致。"""
    _create_user()
    data = _login(client).json()["data"]
    headers = _bearer(data["access_token"])
    assert client.post("/api/v1/tasks", json={"title": "登出前"}, headers=headers).status_code == 201

    before = _row_counts()
    resp = client.post("/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]})
    assert resp.status_code == 200
    after = _row_counts()

    for table in BUSINESS_TABLES:
        assert after[table] == before[table], f"登出后 {table} 行数被改动"
    assert after["audit_logs"] == before["audit_logs"] + 1  # 登出留痕（§2.3）

    # 仅 refresh 行被撤销（revoked_at 更新，不删行）
    rows = _token_rows()
    assert rows and all(row.revoked_at is not None for row in rows)

    # 数据原样：重登后仍读得到
    relogin = _login(client).json()["data"]
    listed = client.get("/api/v1/tasks", headers=_bearer(relogin["access_token"]))
    assert [item["title"] for item in listed.json()["data"]] == ["登出前"]


def test_m02_member_cannot_read_others(auth_env, client):
    """M-02：member 直访他人任务 / 资源 → 403 + result=denied。"""
    alice = _create_user(username="m02_alice", role="member")
    bob = _create_user(username="m02_bob", role="member")
    alice_task = _make_task(alice, "alice 的私活", client_uuid="m02-alice")
    bob_task = _make_task(bob, "bob 的私活", client_uuid="m02-bob")
    headers = _bearer(_login(client, "m02_alice").json()["data"]["access_token"])

    # 列表：只含自己（owner_id 过滤生效）
    listed = client.get("/api/v1/tasks", headers=headers)
    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()["data"]} == {alice_task}

    # 直访他人：403 + ACL_DENIED，不用 404 掩盖越权
    resp = client.get(f"/api/v1/tasks/{bob_task}", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACL_DENIED"
    denied = _audits(result="denied", action="task:read")
    assert any(a.actor_id == alice and a.target_id == str(bob_task) for a in denied)


def test_m03_leader_reads_group_members_tasks(auth_env, client):
    """M-03：leader 读组内成员任务列表与详情 → 200；跨组成员不出现。"""
    leader = _create_user(username="m03_leader", role="leader")
    li = _create_user(username="m03_li", role="member")
    wu = _create_user(username="m03_wu", role="member")
    zhao = _create_user(username="m03_zhao", role="member")
    _make_group("m03-研发组", leader, [li, wu])
    _make_group("m03-市场组", None, [zhao])

    leader_task = _make_task(leader, "组长的任务")
    li_task = _make_task(li, "li 的组内任务")
    wu_task = _make_task(wu, "wu 的组内任务")
    zhao_task = _make_task(zhao, "zhao 的跨组任务")
    headers = _bearer(_login(client, "m03_leader").json()["data"]["access_token"])

    listed = client.get("/api/v1/tasks", headers=headers)
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["data"]}
    assert ids == {leader_task, li_task, wu_task}
    assert zhao_task not in ids  # 跨组不出现

    detail = client.get(f"/api/v1/tasks/{li_task}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["owner_id"] == li

    assert _audits(result="denied") == []  # 合法读不留 denied


def test_m04_leader_cannot_read_cross_group(auth_env, client):
    """M-04：leader 读跨组任务 → 403 + result=denied。"""
    leader = _create_user(username="m04_leader", role="leader")
    li = _create_user(username="m04_li", role="member")
    zhao = _create_user(username="m04_zhao", role="member")
    _make_group("m04-研发组", leader, [li])
    _make_group("m04-市场组", None, [zhao])
    zhao_task = _make_task(zhao, "跨组任务")
    headers = _bearer(_login(client, "m04_leader").json()["data"]["access_token"])

    resp = client.get(f"/api/v1/tasks/{zhao_task}", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACL_DENIED"
    denied = _audits(result="denied", action="task:read")
    assert any(a.actor_id == leader and a.target_id == str(zhao_task) for a in denied)


def test_m05_boss_reads_all_aggregate(auth_env, client):
    """M-05：boss 读全员聚合 → 200；每行 owner_id 属全员。"""
    boss = _create_user(username="m05_boss", role="boss")
    leader = _create_user(username="m05_leader", role="leader")
    alice = _create_user(username="m05_alice", role="member")
    _make_group("m05-研发组", leader, [alice])

    task_ids = {
        _make_task(boss, "boss 的任务"),
        _make_task(leader, "leader 的任务"),
        _make_task(alice, "alice 的任务"),
    }
    headers = _bearer(_login(client, "m05_boss").json()["data"]["access_token"])

    listed = client.get("/api/v1/tasks", headers=headers)
    assert listed.status_code == 200
    rows = listed.json()["data"]
    assert {row["id"] for row in rows} == task_ids
    assert {row["owner_id"] for row in rows} == {boss, leader, alice}


def test_m06_private_review_body_hidden(auth_env, client):
    """M-06：任何非作者角色读他人 private 复盘详情 → 403；列表事实可见正文空。

    boss 是「全员只读」角色（review:read(fact)），用它验证 private 不因数据范围
    放宽而泄露正文——正文只有作者本人可读（review:read(body) 条件①）。
    """
    author = _create_user(username="m06_author", role="member")
    _create_user(username="m06_boss", role="boss")
    with session_scope() as session:
        row = Review(
            owner_id=author,
            kind="daily",
            period_start=date(2026, 12, 1),
            period_end=date(2026, 12, 1),
            sections={"one_line": "私密一句话"},
            content="私密正文",
            visibility="private",
            status="final",
            source="manual",
        )
        session.add(row)
        session.flush()
        review_id = int(row.id)

    headers = _bearer(_login(client, "m06_boss").json()["data"]["access_token"])

    # 详情：正文不可读 → 403 + denied 审计（审计动作 review:read(body)）
    detail = client.get(f"/api/v1/reviews/{review_id}", headers=headers)
    assert detail.status_code == 403
    assert detail.json()["error"]["code"] == "ACL_DENIED"
    denied = _audits(result="denied", action="review:read(body)")
    assert any(a.target_id == str(review_id) for a in denied)

    # 列表：事实（周期 / status=final）可见，正文置空
    listed = client.get("/api/v1/reviews", params={"kind": "daily"}, headers=headers)
    assert listed.status_code == 200
    item = next(i for i in listed.json()["data"] if i["id"] == review_id)
    assert item["status"] == "final", "「已提交」事实必须可见"
    assert item["body_visible"] is False
    assert item["sections"] is None and item["content"] is None

    # 作者本人可读全文（对照：条件①的正面用例）
    author_headers = _bearer(_login(client, "m06_author").json()["data"]["access_token"])
    own = client.get(f"/api/v1/reviews/{review_id}", headers=author_headers)
    assert own.status_code == 200
    assert own.json()["data"]["content"] == "私密正文"


def test_m07_leader_assigns_task_in_group_only(auth_env, client):
    """M-07：leader 给组员建任务（owner=组员）200；跨组 403 + 审计。"""
    leader = _create_user(username="m07_leader", role="leader")
    li = _create_user(username="m07_li", role="member")
    zhao = _create_user(username="m07_zhao", role="member")
    _create_user(username="m07_admin", role="admin")
    _make_group("m07-研发组", leader, [li])
    _make_group("m07-市场组", None, [zhao])
    headers = _bearer(_login(client, "m07_leader").json()["data"]["access_token"])

    # 组内代建：owner=组员，change_log 的 actor 是组长（归属与操作者分离）
    created = client.post(
        "/api/v1/tasks",
        json={"title": "派给 li 的活", "owner_id": li, "client_uuid": "m07-assign"},
        headers=headers,
    )
    assert created.status_code == 201
    body = created.json()["data"]
    assert body["owner_id"] == li
    with session_scope() as session:
        log = session.execute(
            select(ChangeLog).where(
                ChangeLog.entity_type == "task",
                ChangeLog.entity_id == str(body["id"]),
                ChangeLog.op == "create",
            )
        ).scalar_one()
        assert log.owner_id == li
        assert log.actor_id == leader

    # 跨组：403 + denied 审计
    cross = client.post("/api/v1/tasks", json={"title": "越权派单", "owner_id": zhao}, headers=headers)
    assert cross.status_code == 403
    assert cross.json()["error"]["code"] == "ACL_DENIED"
    denied = _audits(result="denied", action="task:assign(group)")
    assert any(a.actor_id == leader and a.target_id == str(zhao) for a in denied)

    # §四：task:assign(group) 仅 leader —— admin 代建同样被拒
    admin_headers = _bearer(_login(client, "m07_admin").json()["data"]["access_token"])
    as_admin = client.post(
        "/api/v1/tasks", json={"title": "admin 代建", "owner_id": li}, headers=admin_headers
    )
    assert as_admin.status_code == 403
    assert as_admin.json()["error"]["code"] == "ACL_DENIED"


def test_m08_admin_manages_accounts(auth_env, client):
    """M-08：admin 建三类账号 + 超管补齐五类；重置密码、停用 → 200，停用后登录 401。"""
    _create_user(username="m08_actor", role="admin")
    headers = _bearer(_login(client, "m08_actor").json()["data"]["access_token"])

    # admin 仅限三类（§五「✅限三类」）：member / leader / boss
    created = {}
    for role in ("member", "leader", "boss"):
        resp = client.post(
            "/api/v1/admin/users",
            json={"username": f"m08_{role}", "role": role, "display_name": f"M08 {role}"},
            headers=headers,
        )
        assert resp.status_code == 201, role
        body = resp.json()["data"]
        assert body["user"]["role"] == role
        assert body["user"]["must_change_password"] is True  # 首登强制改密（M-15）
        created[role] = body

    # admin / super_admin 两类由超管创建，补齐五类账号
    _create_user(username="m08_root", role="super_admin")
    root_headers = _bearer(_login(client, "m08_root").json()["data"]["access_token"])
    for role in ("admin", "super_admin"):
        resp = client.post(
            "/api/v1/admin/users",
            json={"username": f"m08_{role}", "role": role},
            headers=root_headers,
        )
        assert resp.status_code == 201, role

    assert len(_audits(action="user.create", result="ok")) == 5  # 五类齐 + 审计

    member = created["member"]
    member_id = member["user"]["id"]
    initial_password = member["initial_password"]

    # 初始口令可登录（must_change_password 只拦业务 API）
    first_login = _login(client, "m08_member", initial_password)
    assert first_login.status_code == 200
    assert first_login.json()["data"]["user"]["must_change_password"] is True

    # 重置密码：旧口令 401、新口令 200，既有会话被撤销
    reset = client.post(f"/api/v1/admin/users/{member_id}/reset-password", headers=headers)
    assert reset.status_code == 200
    new_password = reset.json()["data"]["initial_password"]
    assert new_password != initial_password
    assert reset.json()["data"]["revoked_sessions"] >= 1
    assert _login(client, "m08_member", initial_password).status_code == 401
    assert _login(client, "m08_member", new_password).status_code == 200

    # 停用：登录 401 + AUTH_ACCOUNT_INACTIVE
    deactivated = client.post(f"/api/v1/admin/users/{member_id}/deactivate", headers=headers)
    assert deactivated.status_code == 200
    blocked = _login(client, "m08_member", new_password)
    assert blocked.status_code == 401
    assert blocked.json()["error"]["code"] == "AUTH_ACCOUNT_INACTIVE"

    # 审计三件套（§5.1 尾注）
    assert _audits(action="user.reset_password", result="ok")
    assert _audits(action="user.deactivate", result="ok")


def test_m09_admin_cannot_grant_admin_role(auth_env, client):
    """M-09：admin 分配 role=admin / super_admin → 403 + denied 审计；超管对照 200。"""
    admin_id = _create_user(username="m09_admin", role="admin")
    member_id = _create_user(username="m09_member", role="member")
    headers = _bearer(_login(client, "m09_admin").json()["data"]["access_token"])

    # 建号时提权：两个管理员角色均 403 + ACL_DENIED，且用户不落库
    for role in ("admin", "super_admin"):
        resp = client.post(
            "/api/v1/admin/users",
            json={"username": f"m09_escalate_{role}", "role": role},
            headers=headers,
        )
        assert resp.status_code == 403, role
        assert resp.json()["error"]["code"] == "ACL_DENIED"

    denied = _audits(result="denied", action="role:assign(all)")
    assert {a.target_id for a in denied} == {"admin", "super_admin"}
    assert all(a.actor_id == admin_id for a in denied)
    with session_scope() as session:
        usernames = set(session.execute(select(User.username)).scalars())
    assert "m09_escalate_admin" not in usernames
    assert "m09_escalate_super_admin" not in usernames

    # PATCH 改角色同理：member → admin 被拒，库内角色不变
    patched = client.patch(
        f"/api/v1/admin/users/{member_id}/role",
        json={"role": "admin"},
        headers=headers,
    )
    assert patched.status_code == 403
    assert patched.json()["error"]["code"] == "ACL_DENIED"
    with session_scope() as session:
        assert session.get(User, member_id).role == "member"

    # 条件②范围内放行：admin 可把 member 改为 leader
    allowed = client.patch(
        f"/api/v1/admin/users/{member_id}/role",
        json={"role": "leader"},
        headers=headers,
    )
    assert allowed.status_code == 200
    assert allowed.json()["data"]["user"]["role"] == "leader"

    # super_admin 对照组：授予 admin 放行 + 成功审计
    root_id = _create_user(username="m09_root", role="super_admin")
    root_headers = _bearer(_login(client, "m09_root").json()["data"]["access_token"])
    granted = client.patch(
        f"/api/v1/admin/users/{member_id}/role",
        json={"role": "admin"},
        headers=root_headers,
    )
    assert granted.status_code == 200
    assert granted.json()["data"]["user"]["role"] == "admin"
    ok_audit = _audits(action="user.assign_role", result="ok")
    assert any(a.actor_id == root_id and a.target_id == str(member_id) for a in ok_audit)


def test_m10_admin_backup_and_restore(auth_env, backup_env, client):
    """M-10：admin 备份 → 恢复演练一次；行数一致；action='backup.restore.applied' 留痕。"""
    admin_id = _create_user(username="m10_admin", role="admin")
    headers = _bearer(_login(client, "m10_admin").json()["data"]["access_token"])
    assert (
        client.post("/api/v1/tasks", json={"title": "备份时刻的数据"}, headers=headers).status_code
        == 201
    )

    before = _row_counts()
    created = client.post("/api/v1/admin/backups", headers=headers)
    assert created.status_code == 201
    name = created.json()["data"]["name"]
    assert created.json()["data"]["has_manifest"] is True

    # 备份之后再写一行——恢复把它冲掉，行数回到备份时点
    assert (
        client.post("/api/v1/tasks", json={"title": "恢复要冲掉的数据"}, headers=headers).status_code
        == 201
    )
    assert _row_counts()["tasks"] == before["tasks"] + 1

    prepared = client.post(f"/api/v1/admin/backups/{name}/restore", headers=headers)
    assert prepared.status_code == 200
    assert prepared.json()["data"]["pending"] is True
    assert prepared.json()["data"]["restart_required"] is True

    from app.services.backup_service import apply_pending_restore

    outcome = apply_pending_restore()  # 模拟重启后的启动钩子（§6.2 第二段）
    assert outcome["applied"] is True

    after = _row_counts()
    for table in BUSINESS_TABLES:
        assert after[table] == before[table], f"恢复后 {table} 行数不一致"
    listed = client.get("/api/v1/tasks", headers=headers)
    assert [item["title"] for item in listed.json()["data"]] == ["备份时刻的数据"]

    # 第二段审计写在恢复后的新库（第一段 backup.restore 随旧库被替换）
    applied = _audits(action="backup.restore.applied", result="ok")
    assert applied and applied[-1].actor_id == admin_id


def test_m11_super_admin_dangerous_ops_need_confirm(auth_env, backup_env, client):
    """M-11：super_admin db:reset 不带二次确认 400 / 带确认 200 + action='db.reset'。"""
    root_id = _create_user(username="m11_root", role="super_admin")
    headers = _bearer(_login(client, "m11_root").json()["data"]["access_token"])
    _make_task(root_id, "待清空")

    # 当日无备份 → 409（§6.5：先有退路再动手）
    no_backup = client.post("/api/v1/admin/db/reset", json={"confirm": "m11_root"}, headers=headers)
    assert no_backup.status_code == 409

    assert client.post("/api/v1/admin/backups", headers=headers).status_code == 201
    missing = client.post("/api/v1/admin/db/reset", json={"confirm": ""}, headers=headers)
    assert missing.status_code == 400

    ok = client.post("/api/v1/admin/db/reset", json={"confirm": "m11_root"}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()["data"]["cleared"].get("tasks", 0) >= 1
    assert "users" in ok.json()["data"]["kept"]
    assert any(
        a.action == "db.reset" and a.result == "ok" and a.actor_id == root_id
        for a in _audits(action="db.reset")
    )

    # admin 对照组：403 + denied（危险区仅 super_admin）
    admin_id = _create_user(username="m11_admin", role="admin")
    admin_headers = _bearer(_login(client, "m11_admin").json()["data"]["access_token"])
    denied = client.post(
        "/api/v1/admin/db/reset", json={"confirm": "m11_admin"}, headers=admin_headers
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ACL_DENIED"
    assert any(a.actor_id == admin_id for a in _audits(result="denied", action="db:reset"))


@pytest.mark.skip(reason="真用例见 tests/test_auth.py::test_login_locks_after_fail_limit（M-13，防双写）")
def test_m13_lock_after_fail_limit(auth_env, client):
    """M-13：连续 5 次错误密码 → 锁定 15 分钟，期间正确密码也 401 + 审计。"""


@pytest.mark.skip(
    reason="真用例见 tests/test_auth.py::test_refresh_rotates_and_replay_revokes_all（M-14，防双写）"
)
def test_m14_refresh_replay_revokes_all(auth_env, client):
    """M-14：refresh 轮换后旧 refresh 再用 → 401；全部 refresh 撤销 + 审计。"""


@pytest.mark.skip(
    reason="真用例见 tests/test_auth.py::test_must_change_password_blocks_business_api（M-15，防双写）"
)
def test_m15_must_change_password_blocks_api(auth_env, client):
    """M-15：must_change_password=true 调业务 API → 403；改密后放行。"""


def test_m16_takeover_local_data(auth_env, client):
    """M-16：接管 local 数据 → owner 迁移、行数不变、审计含行数；幂等可重跑。"""
    root_id = _create_user(username="m16_root", role="super_admin")
    local_id = _create_user(username="local", role="super_admin", password=None, is_virtual=True)
    _make_task(local_id, "历史任务-1")
    _make_task(local_id, "历史任务-2")
    headers = _bearer(_login(client, "m16_root").json()["data"]["access_token"])

    before = _row_counts()
    resp = client.post("/api/v1/admin/adopt-local-data", headers=headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["local_user_id"] == local_id
    assert body["moved"] == 2
    assert body["tables"]["tasks"] == 2

    # 全业务表行数不变（只改 owner_id，不删不插）
    after = _row_counts()
    for table in BUSINESS_TABLES:
        assert after[table] == before[table], f"接管后 {table} 行数被改动"
    assert after["audit_logs"] == before["audit_logs"] + 1

    with session_scope() as session:
        migrated = session.execute(select(Task).where(Task.owner_id == root_id)).scalars().all()
        assert {task.title for task in migrated} == {"历史任务-1", "历史任务-2"}
        assert session.execute(select(Task.id).where(Task.owner_id == local_id)).first() is None
        local = session.get(User, local_id)
        assert local is not None and local.is_active is False  # 退役但保留行

    audits = _audits(action="user.adopt_local", result="ok")
    assert len(audits) == 1
    assert audits[0].actor_id == root_id
    assert "rows=2" in (audits[0].detail or "")  # §2.4：detail 记行数

    # 幂等：重复接管 0 行（数据管理页可重复调用，不是一次性脚本）
    again = client.post("/api/v1/admin/adopt-local-data", headers=headers)
    assert again.status_code == 200
    assert again.json()["data"]["moved"] == 0
    assert len(_audits(action="user.adopt_local", result="ok")) == 2

    # 仅超管可接管：admin → 403 + denied
    admin_id = _create_user(username="m16_admin", role="admin")
    admin_headers = _bearer(_login(client, "m16_admin").json()["data"]["access_token"])
    forbidden = client.post("/api/v1/admin/adopt-local-data", headers=admin_headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "ACL_DENIED"
    assert any(a.actor_id == admin_id for a in _audits(result="denied", action="user:adopt_local"))


def test_m17_login_payload_carries_permissions(auth_env, client):
    """M-17（M4b-F 走查补充）：登录载荷下发权限点原样集（含 `x:*` 通配）。

    前端 can() 与后端 has_permission 同构做预防性渲染（隐藏无权限卡片、免发注定 403 的
    请求）；权限真源仍是 ROLE_PERMISSIONS，后端 require 是唯一安全边界。
    """
    _create_user(username="m17_leader", role="leader")
    _create_user(username="m17_admin", role="admin")

    leader = _login(client, "m17_leader").json()["data"]
    leader_perms = leader["user"]["permissions"]
    assert "task:assign(group)" in leader_perms  # leader 点集在列
    assert "settings:*" not in leader_perms
    assert "settings:read" not in leader_perms

    admin = _login(client, "m17_admin").json()["data"]
    admin_perms = admin["user"]["permissions"]
    assert "settings:*" in admin_perms  # 通配原样下发，不展开
    assert "role:assign(all)" not in admin_perms  # 条件②：仅超管持有

    # 后端边界不受前端渲染影响：leader 直访设置接口仍 403 + denied 审计
    headers = _bearer(leader["access_token"])
    denied = client.get("/api/v1/settings/ai", headers=headers)
    assert denied.status_code == 403
    assert any(a.actor_name == "m17_leader" for a in _audits(result="denied", action="settings:read"))
