"""五角色权限矩阵用例骨架（M4a 第 2 步建立，权限矩阵 §5.1）。

M-01~M-16 全部可收集。本步即可真跑的两条只依赖已交付的鉴权栈：
- M-01 五角色各登录读写自有数据（owner_id 过滤生效）；
- M-12 登出只撤销令牌，业务表行数与 change_log 游标不变。

M-13/14/15 的真用例在 `tests/test_auth.py`（避免双写），本文件 skip 占位。
其余用例依赖的能力写在各自 skip reason 里（查询层 DATA_SCOPE / 管理路由 /
危险操作 / 接管动作），M4a 第 3 步起逐个把 skip 换成实现。

审计口径（§5.1 尾注）：每条用例同时断言 `audit_logs(action, result, actor_id)`——
「越权必被拒 + 审计」是 M4 验收原文，缺审计即失败。
"""
import sqlite3

import pytest
from sqlalchemy import select

from app.core import security
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import RefreshToken, Task, User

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


def test_m01_five_roles_read_own_data(auth_env, client):
    """M-01：五角色各登录读写自有数据 → 200；owner_id 过滤互相不可见。"""
    owners = {}
    for role in ROLES:
        username = f"m01_{role}"
        owners[username] = _create_user(username=username, role=role)
        token = _login(client, username).json()["data"]["access_token"]
        headers = _bearer(token)

        created = client.post(
            "/api/v1/tasks",
            json={"title": f"任务-{role}", "client_uuid": f"m01-{role}"},
            headers=headers,
        )
        assert created.status_code == 201, role

        listed = client.get("/api/v1/tasks", headers=headers)
        assert listed.status_code == 200, role
        titles = [item["title"] for item in listed.json()["data"]]
        assert titles == [f"任务-{role}"], f"{role} 看到了不属于自己的任务"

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


@pytest.mark.skip(
    reason="依赖查询层 DATA_SCOPE 过滤与 403 判定（M4a 第 3 步）；落地后断言 403 + audit denied"
)
def test_m02_member_cannot_read_others(auth_env, client):
    """M-02：member 直访他人任务 / 资源 → 403 + result=denied。"""


@pytest.mark.skip(
    reason="依赖 leader 的 DATA_SCOPE=group 查询扩展（M4a 第 3 步）；跨组行不得出现"
)
def test_m03_leader_reads_group_members_tasks(auth_env, client):
    """M-03：leader 读组内成员任务列表与详情 → 200；跨组成员不出现。"""


@pytest.mark.skip(
    reason="依赖组边界判定 + 404/403 口径（M4a 第 3 步）；跨组直访必须 403 + 审计"
)
def test_m04_leader_cannot_read_cross_group(auth_env, client):
    """M-04：leader 读跨组任务 → 403 + result=denied。"""


@pytest.mark.skip(
    reason="依赖 boss 的 DATA_SCOPE=all 聚合查询（M4a 第 3 步）；每行 owner_id 属全员"
)
def test_m05_boss_reads_all_aggregate(auth_env, client):
    """M-05：boss 读全员聚合 → 200；每行 owner_id 属全员。"""


@pytest.mark.skip(
    reason="依赖复盘模块与 visibility 过滤（M4b）；private 正文仅作者可读，事实字段仍可见"
)
def test_m06_private_review_body_hidden(auth_env, client):
    """M-06：任何非作者角色读他人 private 复盘详情 → 403 或正文空；事实「已提交」可见。"""


@pytest.mark.skip(
    reason="依赖 task:write(assign) 权限点与 owner 参数化（M4a 第 3 步）"
)
def test_m07_leader_assigns_task_in_group_only(auth_env, client):
    """M-07：leader 给组员建任务（owner=组员）200；跨组 403 + 审计。"""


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