"""文件桥后端副本契约（M2-C，LOCAL-BRIDGE §四/§七/§八）。

锁的语义：
- 根副本幂等登记 / 软删复活 / stale 读时标记（§四：不改库，提示重新登记）；
- 索引增量覆盖：final 批删除本轮未出现的行（§七.2 全量 diff），派生数据不进
  change_log（D-20）；
- 删除根：索引物理清理 + 资料清引用归档（§三.2：资料是用户资产，不删行）；
- 审计上报落 `audit_logs(action=fs.open)`，detail 不含完整绝对路径（§八）；
- 权限沿用 material:*（文件管理属知识/资料域，不发明新权限点）。
"""

from sqlalchemy import select

from app.db.engine import session_scope
from app.db.models import AuditLog, ChangeLog, FileNode

FILES = "/api/v1/files"
MATERIALS = "/api/v1/materials"


def _err(resp):
    return resp.json()["error"]["code"]


def register_root(client, path, **body):
    resp = client.post(f"{FILES}/roots", json={"path": str(path), **body})
    assert resp.status_code == 201, resp.text[:300]
    return resp.json()["data"]


def _entries(*paths):
    return [{"rel_path": rel, "name": rel.split("/")[-1], "is_dir": False, "size": 1} for rel in paths]


def test_root_register_idempotent_stale_and_revive(client, tmp_path):
    """同路径重复登记幂等；目录缺失 → stale 标记；删除后重新登记复活同一行。"""
    root = register_root(client, tmp_path, label="测试根")
    assert root["stale"] is False and root["node_count"] == 0
    assert root["label"] == "测试根"

    again = register_root(client, tmp_path)
    assert again["id"] == root["id"], "同路径重复登记必须幂等返回现有行"

    ghost = register_root(client, tmp_path / "not-exists")
    assert ghost["stale"] is True, "目录不存在 → 读时标记 stale（库存档不改）"

    assert client.delete(f"{FILES}/roots/{root['id']}").status_code == 200
    listing = client.get(f"{FILES}/roots").json()["data"]
    assert all(item["id"] != root["id"] for item in listing)

    revived = register_root(client, tmp_path)
    assert revived["id"] == root["id"], "软删行复活（部分唯一索引只约束 active 行）"


def test_index_upsert_and_final_diff(client, tmp_path):
    """增量覆盖：批内 upsert，final 批删除本轮未出现的行（全量 diff）。"""
    rid = register_root(client, tmp_path)["id"]

    first = client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "scan_started_at": "2026-12-07T10:00:00",
            "final": True,
            "entries": _entries("a.txt", "b.txt", "src/c.txt"),
        },
    )
    assert first.status_code == 200, first.text[:300]
    body = first.json()["data"]
    assert body["mode"] == "full", "缺省 mode 必须是 full（旧客户端兼容）"
    assert (body["upserted"], body["deleted"], body["total"]) == (3, 0, 3)

    second = client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "scan_started_at": "2026-12-07T11:00:00",
            "final": True,
            "entries": _entries("a.txt", "b.txt"),
        },
    )
    body2 = second.json()["data"]
    assert (body2["deleted"], body2["total"]) == (1, 2), "本轮未出现的行必须被 diff 删除"

    emptied = client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "scan_started_at": "2026-12-07T12:00:00",
            "final": True,
            "entries": [],
        },
    )
    body3 = emptied.json()["data"]
    assert (body3["deleted"], body3["total"]) == (2, 0)

    # 派生数据不进 change_log（D-20）
    with session_scope() as session:
        changes = (
            session.execute(select(ChangeLog).where(ChangeLog.entity_type == "file_node")).scalars().all()
        )
    assert changes == []


def test_index_entry_validation(client, tmp_path):
    """rel_path 空 / 含父目录段 → 400 带码（不是 500）。"""
    rid = register_root(client, tmp_path)["id"]

    bad = client.post(
        f"{FILES}/index",
        json={"root_id": rid, "entries": [{"rel_path": "../escape.txt", "name": "escape.txt"}]},
    )
    assert bad.status_code == 422, bad.text[:300]
    assert _err(bad) == "FILE_INDEX_ENTRY_INVALID"

    blank = client.post(
        f"{FILES}/index",
        json={"root_id": rid, "entries": [{"rel_path": "  ", "name": "x"}]},
    )
    assert blank.status_code == 422
    assert _err(blank) == "FILE_INDEX_ENTRY_INVALID"


def test_index_stale_root_rejected(client, tmp_path):
    """根目录已失效：拒扫 409 ROOT_STALE（执行层主进程本应拦在前面，副本侧再拦一次）。"""
    ghost = register_root(client, tmp_path / "gone")
    resp = client.post(
        f"{FILES}/index",
        json={"root_id": ghost["id"], "entries": _entries("x.txt"), "final": True},
    )
    assert resp.status_code == 409, resp.text[:300]
    assert _err(resp) == "ROOT_STALE"


def test_index_incremental_mode_skips_full_diff(client, tmp_path):
    """TD-33：incremental 只应用变更行 + removed 清单；未提交的行保持不动（无全量 diff）。"""
    rid = register_root(client, tmp_path)["id"]
    seed = client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "scan_started_at": "2026-12-13T10:00:00",
            "final": True,
            "entries": _entries("a.txt", "b.txt", "src/c.txt"),
        },
    )
    assert seed.json()["data"]["total"] == 3

    resp = client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "mode": "incremental",
            "final": True,
            # b 是真实变更行（size 1→2），必须被 upsert
            "entries": [{"rel_path": "b.txt", "name": "b.txt", "is_dir": False, "size": 2}],
            "removed": ["a.txt"],
        },
    )
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()["data"]
    assert body["mode"] == "incremental"
    assert (body["upserted"], body["deleted"], body["total"]) == (1, 1, 2)

    # src/c.txt 本轮未提交但**不能**被全量 diff 删掉——这就是与 full 的语义差别
    with session_scope() as session:
        rows = session.execute(select(FileNode).where(FileNode.root_id == rid)).scalars().all()
    assert sorted(r.rel_path for r in rows) == ["b.txt", "src/c.txt"]

    # final 仍要推进 last_scan_at（列表页展示口径）
    listing = client.get(f"{FILES}/roots").json()["data"]
    assert next(item for item in listing if item["id"] == rid)["last_scan_at"] is not None


def test_index_incremental_removed_validation(client, tmp_path):
    """removed 走与 entries 同一套 rel_path 纪律：父目录段 → 422 带码。"""
    rid = register_root(client, tmp_path)["id"]
    bad = client.post(
        f"{FILES}/index",
        json={"root_id": rid, "mode": "incremental", "final": True, "removed": ["../escape.txt"]},
    )
    assert bad.status_code == 422, bad.text[:300]
    assert _err(bad) == "FILE_INDEX_ENTRY_INVALID"

    blank = client.post(
        f"{FILES}/index",
        json={"root_id": rid, "mode": "incremental", "final": True, "removed": ["  "]},
    )
    assert blank.status_code == 422
    assert _err(blank) == "FILE_INDEX_ENTRY_INVALID"


def test_delete_root_cascades_index_and_detaches_materials(client, tmp_path):
    """删根：索引物理清理（派生数据）+ 资料清引用归档（用户资产，§三.2）。"""
    rid = register_root(client, tmp_path)["id"]
    client.post(
        f"{FILES}/index",
        json={
            "root_id": rid,
            "scan_started_at": "2026-12-07T10:00:00",
            "final": True,
            "entries": _entries("a.txt", "b.txt"),
        },
    )
    created = client.post(
        MATERIALS,
        json={"kind": "file", "title": "项目文档", "file_root_id": rid, "rel_path": "a.txt"},
    )
    assert created.status_code == 201, created.text[:300]
    mid = created.json()["data"]["id"]

    with session_scope() as session:
        assert session.execute(select(FileNode).where(FileNode.root_id == rid)).scalars().all()

    assert client.delete(f"{FILES}/roots/{rid}").status_code == 200

    row = client.get(f"{MATERIALS}/{mid}").json()["data"]
    assert row["status"] == "archived" and row["file_root_id"] is None, "资料不删行：清引用 + 归档"

    with session_scope() as session:
        assert session.execute(select(FileNode).where(FileNode.root_id == rid)).scalars().all() == []


def test_audit_report_written_without_absolute_path(client):
    """§八：ok/denied 都落 audit_logs(fs.open)；detail 只记 op/root_label/rel_path。"""
    ok = client.post(
        f"{FILES}/audit",
        json={"op": "open-path", "result": "ok", "root_label": "work", "rel_path": "src/main.ts"},
    )
    assert ok.status_code == 200, ok.text[:300]
    denied = client.post(
        f"{FILES}/audit",
        json={
            "op": "show-item",
            "result": "denied",
            "code": "PATH_NOT_ALLOWED",
            "root_label": "work",
            "rel_path": "..\\secret.txt",
        },
    )
    assert denied.status_code == 200

    with session_scope() as session:
        rows = (
            session.execute(select(AuditLog).where(AuditLog.action == "fs.open").order_by(AuditLog.id))
            .scalars()
            .all()
        )
    assert [r.result for r in rows] == ["ok", "denied"]
    assert "PATH_NOT_ALLOWED" in (rows[1].detail or "")
    assert "C:\\" not in (rows[0].detail or ""), "detail 不记完整绝对路径（SECURITY §五）"


def test_files_requires_material_permission(auth_env, client, tmp_path):
    """boss 无 material:*（§四）→ 403 + denied：文件域不发明新权限点。"""
    from app.core import security
    from app.db.models import User

    with session_scope() as session:
        session.add(
            User(
                username="files_boss",
                display_name="Boss",
                role="boss",
                password_hash=security.hash_password("Passw0rd-123"),
            )
        )
    token = client.post(
        "/api/v1/auth/login",
        json={"username": "files_boss", "password": "Passw0rd-123", "device_name": "pytest"},
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    resp = client.post(f"{FILES}/roots", json={"path": str(tmp_path)}, headers=headers)
    assert resp.status_code == 403, resp.text[:300]
    assert _err(resp) == "ACL_DENIED"
    assert client.get(f"{FILES}/roots", headers=headers).status_code == 403
