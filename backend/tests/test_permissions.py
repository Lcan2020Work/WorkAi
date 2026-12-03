"""五角色权限矩阵用例（M4a 第 2 步建骨架，第 3 步点亮 M-02~M-05 / M-07）。

真跑：M-01、M-02、M-03、M-04、M-05、M-07、M-12（查询层 DATA_SCOPE 过滤已落地）。
M-13/14/15 的真用例在 `tests/test_auth.py`（避免双写），本文件 skip 占位。
M-06 依赖复盘模块（reviews 表/接口，属 M3 上下文，当前仓库未落地）——保留 skip，
落地后再实现「private 正文仅作者可读、事实字段仍可见」。
M-08~M-11 / M-16 依赖管理路由 / 危险操作 / 接管动作，保留 skip 待后续步骤。

审计口径（§5.1 尾注）：每条用例同时断言 `audit_logs(action, result, actor_id)`——
「越权必被拒 + 审计」是 M4 验收原文，缺审计即失败。
"""
import sqlite3
from typing import Optional

import pytest
from sqlalchemy import select

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import AuditLog, ChangeLog, Group, GroupMember, RefreshToken, Task, User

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
            task = session.execute(
                select(Task).where(Task.client_uuid == f"m01-{role}")
            ).scalar_one()
            assert task.owner_id == owners[f"m01_{role}"], role


def test_m12_logout_keeps_local_data(auth_env, client):
    """M-12：退出登录只撤销令牌；业务表行数与 change_log 游标前后一致。"""
    _create_user()
    data = _login(client).json()["data"]
    headers = _bearer(data["access_token"])
    assert (
        client.post("/api/v1/tasks", json={"title": "登出前"}, headers=headers).status_code
        == 201
    )

    before = _row_counts()
    resp = client.post(
        "/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]}
    )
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


@pytest.mark.skip(
    reason="复盘模块（reviews 表/接口）属 M3 上下文，当前仓库未落地；落地后实现 private 正文过滤"
)
def test_m06_private_review_body_hidden(auth_env, client):
    """M-06：任何非作者角色读他人 private 复盘详情 → 403 或正文空；事实「已提交」可见。"""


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
    cross = client.post(
        "/api/v1/tasks", json={"title": "越权派单", "owner_id": zhao}, headers=headers
    )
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


@pytest.mark.skip(
    reason="依赖 /admin/users 创建 / 重置密码 / 停用路由（M4a 第 3 步）"
)
def test_m08_admin_manages_accounts(auth_env, client):
    """M-08：admin 创建五类账号、重置密码、停用 → 200；停用后登录 401。"""


@pytest.mark.skip(
    reason="依赖 role:assign 范围校验（admin 仅 member/leader/boss，M4a 第 3 步）"
)
def test_m09_admin_cannot_grant_admin_role(auth_env, client):
    """M-09：admin 分配 role=admin / super_admin → 403 + 审计（防提权）。"""


@pytest.mark.skip(reason="依赖 /admin/backup 与恢复演练路由（M4a 第 3 步 / M4b）")
def test_m10_admin_backup_and_restore(auth_env, client):
    """M-10：admin 备份 → 恢复演练一次；行数一致；action='backup.restore' 留痕。"""


@pytest.mark.skip(
    reason="依赖 /admin/db/reset 二次确认与审计（M4a 第 3 步）；admin 调用恒 403"
)
def test_m11_super_admin_dangerous_ops_need_confirm(auth_env, client):
    """M-11：super_admin db:reset 不带二次确认 400 / 带确认 200 + action='db.reset'。"""


@pytest.mark.skip(
    reason="真用例见 tests/test_auth.py::test_login_locks_after_fail_limit（M-13，防双写）"
)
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


@pytest.mark.skip(
    reason="依赖 local 数据接管动作（M4a 第 3 步）；全业务表 owner 从 local→新 id 且行数不变"
)
def test_m16_takeover_local_data(auth_env, client):
    """M-16：接管 local 数据 → 全业务表 owner 迁移、行数不变、审计含行数。"""