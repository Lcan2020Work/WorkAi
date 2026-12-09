"""数据管理页用例（M4b-D，AI助手与数据管理 §6）：备份/恢复/存储/导出导入/危险区/组/审计。

覆盖口径：
- 备份：sqlite3 Backup API 产物 + SHA256 清单 + 倒序列表 + 保留策略修剪；
- 恢复：两段式（prepare 校验落 pending → apply 替换 + 回退钩子），坏文件/无清单/路径穿越一律拒绝；
- 危险区：admin → 403 + denied；super_admin 的 db:reset 两道闸（confirm 400 / 当日备份 409）；
- secret:rotate：旧 access 立即 401、refresh 全撤、重登可用；
- 组管理：§8.2 无环（先建空组再互绑）、全量替换成员、重名 409；
- 审计查看：action 前缀 / actor 模糊 / result / from-to / 游标翻页；
- 导出导入：JSON 全量 + CSV 单表；merge 跳过、overwrite 覆盖、owner 缺失归导入者。

M-10（备份→恢复演练）与 M-11（db:reset 双向）的验收红线在 tests/test_permissions.py。
"""

from datetime import date

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.engine import session_scope
from app.db.models import AuditLog, Task

PASSWORD = "Passw0rd-123"


def _create_user(username="d_admin", role="admin", **overrides) -> int:
    from app.core import security
    from app.db.models import User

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


def _login(client, username="d_admin", password=PASSWORD):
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


def _insert_task(owner_id, title: str, client_uuid=None) -> int:
    with session_scope() as session:
        task = Task(title=title, owner_id=owner_id, client_uuid=client_uuid)
        session.add(task)
        session.flush()
        return int(task.id)


def _task_titles() -> list[str]:
    with session_scope() as session:
        return list(session.execute(select(Task.title).order_by(Task.id)).scalars())


# ── 备份 / 列表 / 修剪 ──────────────────────────────────────────────────
def test_backup_create_and_list(auth_env, backup_env, client):
    """备份落盘两件套（.db + .sha256.json），列表倒序，审计 backup.create。"""
    _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])
    _insert_task(None, "备份前的数据")

    created = client.post("/api/v1/admin/backups", headers=headers)
    assert created.status_code == 201
    entry = created.json()["data"]
    assert entry["name"].startswith("workai-") and entry["name"].endswith(".db")
    assert entry["has_manifest"] is True
    assert entry["size"] > 0
    assert len(entry["sha256"]) == 64
    assert (backup_env / entry["name"]).is_file()
    manifest_file = backup_env / (entry["name"] + ".sha256.json")
    assert manifest_file.is_file()

    # 再建一份（同秒也应避免覆盖：追加序号）
    created2 = client.post("/api/v1/admin/backups", headers=headers)
    assert created2.status_code == 201
    assert created2.json()["data"]["name"] != entry["name"]

    listed = client.get("/api/v1/admin/backups", headers=headers)
    assert listed.status_code == 200
    body = listed.json()["data"]
    assert len(body["items"]) >= 2
    assert body["pending"] is None
    names = [item["name"] for item in body["items"]]
    assert names == sorted(names, reverse=True)  # 倒序

    audits = _audits(action="backup.create", result="ok")
    assert len(audits) >= 2


def test_backup_prune_keeps_limit(auth_env, backup_env, client, monkeypatch):
    """保留策略：超过 backup_keep_daily 份自动删最旧的 workai-*（审计 backup.prune）。"""
    monkeypatch.setenv("BACKUP_KEEP_DAILY", "2")
    get_settings.cache_clear()
    _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])
    _insert_task(None, "修剪数据")

    for _ in range(3):
        assert client.post("/api/v1/admin/backups", headers=headers).status_code == 201
    remaining = list(backup_env.glob("workai-*.db"))
    assert len(remaining) == 2
    assert _audits(action="backup.prune", result="ok")


# ── 恢复两段式（service 级：prepare → apply 全流程）────────────────────
def test_restore_two_stage_and_apply(db, backup_env):
    """prepare 落 pending → apply 替换成备份时刻的数据；pre-restore 备份与审计留存。"""
    from app.services import backup_service

    _insert_task(None, "备份时刻")
    entry = backup_service.create_backup(actor_name="tester")
    _insert_task(None, "恢复要冲掉")
    assert _task_titles() == ["备份时刻", "恢复要冲掉"]

    prepared = backup_service.prepare_restore(entry["name"], actor_name="tester")
    assert prepared["pending"] is True and prepared["restart_required"] is True
    pending = backup_service.pending_restore_info()
    assert pending is not None and pending["name"] == entry["name"]

    outcome = backup_service.apply_pending_restore()
    assert outcome["applied"] is True
    assert _task_titles() == ["备份时刻"]
    assert backup_service.pending_restore_info() is None
    assert list(backup_env.glob("pre-restore-*.db"))  # 恢复前备份存在

    applied = _audits(action="backup.restore.applied", result="ok")
    assert applied and applied[-1].target_id == entry["name"]


def test_restore_rejects_bad_candidates(db, backup_env):
    """恢复前置校验：篡改 / 缺清单 / 路径穿越 / 不存在，四类一律拒绝。"""
    from app.services import backup_service

    _insert_task(None, "校验数据")
    entry = backup_service.create_backup()

    # 篡改文件 → 校验和不匹配
    target = backup_env / entry["name"]
    with target.open("ab") as handle:
        handle.write(b"tampered")
    with pytest.raises(ConflictError):
        backup_service.prepare_restore(entry["name"])

    # 无清单的手工备份 → 不许恢复
    (backup_env / "manual-copy.db").write_bytes(b"not a real db")
    with pytest.raises(ConflictError):
        backup_service.prepare_restore("manual-copy.db")

    # 路径穿越 / 空格等非法文件名 → 422
    for bad in ("../evil.db", "a b.db", "sub/dir.db"):
        with pytest.raises(ValidationError):
            backup_service.prepare_restore(bad)

    # 白名单通过但文件不存在 → 404
    with pytest.raises(NotFoundError):
        backup_service.prepare_restore("missing.db")


# ── 存储占用 ────────────────────────────────────────────────────────────
def test_storage_stats(auth_env, backup_env, client):
    """库体积（page_count/page_size）、表行数清单、备份目录占用。"""
    _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])
    client.post("/api/v1/admin/backups", headers=headers)

    resp = client.get("/api/v1/admin/storage", headers=headers)
    assert resp.status_code == 200
    stats = resp.json()["data"]
    assert stats["database"]["page_count"] > 0
    assert stats["database"]["page_size"] >= 512
    assert stats["database"]["size"] > 0
    names = {item["name"] for item in stats["tables"]}
    assert {"users", "tasks", "audit_logs", "search_index"} <= names
    users_row = next(item for item in stats["tables"] if item["name"] == "users")
    assert users_row["rows"] >= 1
    assert stats["backups"]["count"] == 1
    assert stats["backups"]["total_size"] > 0


# ── 导出 / 导入 ─────────────────────────────────────────────────────────
def test_export_import_roundtrip(auth_env, backup_env, client):
    """JSON 全量导出 → merge 跳过 → overwrite 覆盖 → owner 缺失归导入者；CSV 只出。"""
    admin_id = _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])
    created = client.post(
        "/api/v1/tasks",
        json={"title": "导出任务", "client_uuid": "d-export-1"},
        headers=headers,
    )
    assert created.status_code == 201

    exported = client.get("/api/v1/admin/export", headers=headers)
    assert exported.status_code == 200
    payload = exported.json()
    assert payload["schema_version"] == 1
    task_rows = [row for row in payload["tables"]["tasks"] if row["title"] == "导出任务"]
    assert len(task_rows) == 1

    csv_resp = client.get("/api/v1/admin/export?format=csv&table=tasks", headers=headers)
    assert csv_resp.status_code == 200
    assert "id" in csv_resp.text.splitlines()[0]
    assert "导出任务" in csv_resp.text
    # CSV 未指定表 → 422
    assert client.get("/api/v1/admin/export?format=csv", headers=headers).status_code == 422

    merged = client.post("/api/v1/admin/import", json=payload, headers=headers)
    assert merged.status_code == 200
    assert merged.json()["data"]["totals"]["skipped"] >= 1

    for row in payload["tables"]["tasks"]:
        if row["title"] == "导出任务":
            row["title"] = "覆盖后的标题"
    overwritten = client.post("/api/v1/admin/import?mode=overwrite", json=payload, headers=headers)
    assert overwritten.status_code == 200
    assert overwritten.json()["data"]["totals"]["overwritten"] >= 1
    listed = client.get("/api/v1/tasks", headers=headers).json()["data"]
    assert any(item["title"] == "覆盖后的标题" for item in listed)

    # owner 缺失（原库用户不存在）→ 归导入者
    ghost = {
        "schema_version": 1,
        "tables": {
            "tasks": [
                {
                    "id": 9999,
                    "owner_id": 424242,
                    "title": "幽灵归属",
                    "status": "todo",
                    "priority": "medium",
                    "work_date": date.today().isoformat(),
                }
            ]
        },
    }
    ghosted = client.post("/api/v1/admin/import", json=ghost, headers=headers)
    assert ghosted.status_code == 200
    with session_scope() as session:
        row = session.get(Task, 9999)
        assert row is not None and int(row.owner_id) == admin_id

    # 版本不符 → 422
    bad_version = client.post(
        "/api/v1/admin/import", json={"schema_version": 99, "tables": {}}, headers=headers
    )
    assert bad_version.status_code == 422

    assert _audits(action="data.export", result="ok")
    assert len(_audits(action="data.import", result="ok")) >= 2


# ── 危险区权限与 db:reset 流程 ─────────────────────────────────────────
def test_danger_zone_permissions(auth_env, backup_env, client):
    """admin 调危险区三动作 → 403 + denied；backup:* 仍放行。"""
    admin_id = _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])

    cases = (
        ("/api/v1/admin/db/reset", {"confirm": "d_admin"}),
        ("/api/v1/admin/secret/rotate", {}),
        ("/api/v1/admin/registration/toggle", {"enabled": True}),
    )
    for path, body in cases:
        resp = client.post(path, json=body, headers=headers)
        assert resp.status_code == 403, path
        assert resp.json()["error"]["code"] == "ACL_DENIED"

    denied_actions = {item.action for item in _audits(result="denied") if item.actor_id == admin_id}
    assert {"db:reset", "secret:rotate", "registration:toggle"} <= denied_actions

    assert client.post("/api/v1/admin/backups", headers=headers).status_code == 201


def test_db_reset_flow(auth_env, backup_env, client):
    """super_admin：无当日备份 409 → 备份后 confirm="" 为 400 → 正确 confirm 清业务表留身份。"""
    root_id = _create_user(username="d_root", role="super_admin")
    headers = _bearer(_login(client, "d_root").json()["data"]["access_token"])
    assert client.post("/api/v1/tasks", json={"title": "待清空"}, headers=headers).status_code == 201

    blocked = client.post("/api/v1/admin/db/reset", json={"confirm": "d_root"}, headers=headers)
    assert blocked.status_code == 409

    assert client.post("/api/v1/admin/backups", headers=headers).status_code == 201
    for wrong in ("", "d_other"):
        resp = client.post("/api/v1/admin/db/reset", json={"confirm": wrong}, headers=headers)
        assert resp.status_code == 400, wrong

    ok = client.post("/api/v1/admin/db/reset", json={"confirm": "d_root"}, headers=headers)
    assert ok.status_code == 200
    data = ok.json()["data"]
    assert data["cleared"].get("tasks", 0) >= 1
    assert {"users", "refresh_tokens", "audit_logs", "app_settings"} <= set(data["kept"])
    assert client.get("/api/v1/tasks", headers=headers).json()["data"] == []
    assert _audits(action="db.reset", result="ok")[-1].actor_id == root_id


def test_secret_rotate_invalidates_tokens(auth_env, backup_env, client):
    """rotate：旧 access 立即 401、refresh 全撤、重登用新密钥可正常访问。"""
    _create_user(username="d_root", role="super_admin")
    session_data = _login(client, "d_root").json()["data"]
    headers = _bearer(session_data["access_token"])
    assert client.get("/api/v1/tasks", headers=headers).status_code == 200

    rotated = client.post("/api/v1/admin/secret/rotate", headers=headers)
    assert rotated.status_code == 200
    assert rotated.json()["data"]["rotated"] is True
    assert rotated.json()["data"]["revoked_refresh_tokens"] >= 1

    # 旧 access token 用旧密钥签名 → 新密钥校验失败
    assert client.get("/api/v1/tasks", headers=headers).status_code == 401
    # 旧 refresh 已被撤销
    old_refresh = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": session_data["refresh_token"]}
    )
    assert old_refresh.status_code == 401
    # 重登 → 新密钥签发，一切正常
    relogin = _login(client, "d_root").json()["data"]
    assert client.get("/api/v1/tasks", headers=_bearer(relogin["access_token"])).status_code == 200
    assert _audits(action="secret.rotate", result="ok")


# ── 组管理（§6.6 / §8.2 无环）──────────────────────────────────────────
def test_group_manage_flow(auth_env, backup_env, client):
    """建空组 → PATCH 互绑组长 → 全量替换成员 → 重名 409；审计三动作齐全。"""
    _create_user()
    member_a = _create_user(username="d_mem_a", role="member")
    member_b = _create_user(username="d_mem_b", role="member")
    headers = _bearer(_login(client).json()["data"]["access_token"])

    created = client.post(
        "/api/v1/admin/groups", json={"name": "研发一组", "code": "RD1"}, headers=headers
    )
    assert created.status_code == 201
    group = created.json()["data"]["group"]
    assert group["leader_id"] is None  # §8.2：先建空组
    group_id = group["id"]

    patched = client.patch(
        f"/api/v1/admin/groups/{group_id}",
        json={"leader_id": member_a, "description": "前端组"},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["group"]["leader_id"] == member_a
    assert patched.json()["data"]["group"]["leader_name"] == "D_Mem_A"

    members = client.put(
        f"/api/v1/admin/groups/{group_id}/members",
        json={"user_ids": [member_a, member_b]},
        headers=headers,
    )
    assert members.status_code == 200
    assert members.json()["data"]["group"]["member_count"] == 2
    assert {item["user_id"] for item in members.json()["data"]["group"]["members"]} == {
        member_a,
        member_b,
    }

    listed = client.get("/api/v1/admin/groups", headers=headers).json()["data"]
    assert any(item["name"] == "研发一组" and item["member_count"] == 2 for item in listed)

    dup = client.post("/api/v1/admin/groups", json={"name": "研发一组"}, headers=headers)
    assert dup.status_code == 409

    for action in ("group.create", "group.update", "group.members"):
        assert _audits(action=action, result="ok"), action

    # member 无 group:manage → 403 + denied
    member_headers = _bearer(_login(client, "d_mem_a").json()["data"]["access_token"])
    denied = client.get("/api/v1/admin/groups", headers=member_headers)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ACL_DENIED"


# ── 审计查看（§6.6）─────────────────────────────────────────────────────
def test_audit_view_filters_and_pagination(auth_env, backup_env, client):
    """action 前缀 / actor 模糊 / result / from-to 过滤 + 游标翻页 + 非法日期 422。"""
    _create_user()
    headers = _bearer(_login(client).json()["data"]["access_token"])
    client.post("/api/v1/admin/backups", headers=headers)

    today = date.today().isoformat()
    page = client.get(
        f"/api/v1/admin/audit?action=backup&result=ok&from={today}&to={today}",
        headers=headers,
    )
    assert page.status_code == 200
    body = page.json()["data"]
    assert body["total"] >= 1
    assert body["items"] and all(item["action"].startswith("backup") for item in body["items"])

    by_actor = client.get("/api/v1/admin/audit?actor=d_adm", headers=headers).json()["data"]
    assert by_actor["items"]

    first = client.get("/api/v1/admin/audit?page_size=1", headers=headers).json()["data"]
    assert first["page_size"] == 1 and first["next_cursor"]
    second = client.get(
        f"/api/v1/admin/audit?page_size=1&cursor={first['next_cursor']}", headers=headers
    ).json()["data"]
    assert second["items"] and second["items"][0]["id"] < first["items"][0]["id"]

    assert client.get("/api/v1/admin/audit?from=not-a-date", headers=headers).status_code == 422

    _create_user(username="d_mem", role="member")
    member_headers = _bearer(_login(client, "d_mem").json()["data"]["access_token"])
    assert client.get("/api/v1/admin/audit", headers=member_headers).status_code == 403