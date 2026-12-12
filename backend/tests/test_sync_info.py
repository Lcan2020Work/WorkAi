"""`entity → handler` 分发（M2-A）：capture / material / event / project 接入同步协议。

M0-B 时 `_apply_one` 只认 task，其余实体一律 `SYNC_ENTITY_UNSUPPORTED`。
M2-A 起按 entity 分发到三个信息域 + projects 的用例层。本文件锁的协议面：

  - 四个实体 create/update/delete 都能逐条应用，且**同 client_op_id 重放 = duplicate**；
  - 重放/幂等命中必须回原 entity_id（客户端据此回填本地引用）；
  - 版本不符照旧落 `sync_conflicts`（entity_id 通用键，不再只认 task_id）；
  - 未知 op（含 capture 的跨表动作）回 `SYNC_OP_UNSUPPORTED`，不假装成功（D-19）。
"""

import uuid

PUSH = "/api/v1/sync/push"
CHANGES = "/api/v1/sync/changes"
CONFLICTS = "/api/v1/sync/conflicts"
CAPTURES = "/api/v1/captures"
MATERIALS = "/api/v1/materials"
EVENTS = "/api/v1/events"
PROJECTS = "/api/v1/projects"


def op(entity, op_kind="create", payload=None, **over):
    body = {
        "client_op_id": str(uuid.uuid4()),
        "entity": entity,
        "op": op_kind,
        "payload": payload or {},
    }
    body.update(over)
    return body


def push(client, ops, device="pytest-m2"):
    resp = client.post(PUSH, json={"ops": ops, "device_id": device})
    assert resp.status_code == 200, f"整批不该非 200：{resp.status_code} {resp.text[:300]}"
    return resp.json()["data"]


# ── create：落库 + 幂等重放 ──────────────────────────────────────────────
def test_capture_create_and_replay_is_duplicate(client):
    local_ref = str(uuid.uuid4())
    create = op("capture", payload={"content": "sync-灵感"}, client_uuid=local_ref)
    first = push(client, [create])
    assert (first["applied"], first["failures"]) == (1, 0), first
    cid = first["results"][0]["entity_id"]
    assert cid

    again = push(client, [create])
    assert again["duplicates"] == 1, "重放又生效了一次"
    assert again["results"][0]["entity_id"] == cid, "重放没回原 id，客户端无法回填"

    listing = client.get(CAPTURES, params={"q": "sync-灵感"}).json()
    assert listing["meta"]["total"] == 1


def test_material_create_via_sync(client):
    result = push(
        client,
        [op("material", payload={"kind": "link", "title": "sync-资料", "url": "https://example.com"})],
    )
    assert (result["applied"], result["failures"]) == (1, 0), result
    mid = result["results"][0]["entity_id"]
    got = client.get(f"{MATERIALS}/{mid}").json()["data"]
    assert got["title"] == "sync-资料" and got["kind"] == "link"


def test_event_create_via_sync(client):
    result = push(
        client,
        [op("event", payload={"title": "sync-日程", "start_at": "2026-12-03T02:00:00"})],
    )
    assert (result["applied"], result["failures"]) == (1, 0), result
    eid = result["results"][0]["entity_id"]
    got = client.get(f"{EVENTS}/{eid}").json()["data"]
    assert got["title"] == "sync-日程"
    assert got["start_at"].startswith("2026-12-03T02:00:00")


def test_project_create_via_sync_and_duplicate_name_conflicts(client):
    first = push(client, [op("project", payload={"name": "sync-项目"})])
    assert (first["applied"], first["failures"]) == (1, 0), first
    pid = first["results"][0]["entity_id"]
    assert client.get(f"{PROJECTS}/{pid}").json()["data"]["name"] == "sync-项目"

    # 重名走 ConflictError → 该条 status=conflict（不是 failed，客户端要能分辨）
    dup = push(client, [op("project", payload={"name": "sync-项目"})])
    assert dup["conflicts"] == 1, dup
    assert dup["results"][0]["error"]["code"] == "PROJECT_NAME_DUPLICATED"


# ── update / delete ─────────────────────────────────────────────────────
def test_capture_update_and_delete_flow(client):
    created = push(client, [op("capture", payload={"content": "待改"})])
    cid = created["results"][0]["entity_id"]

    patched = push(client, [op("capture", "update", payload={"content": "改过了"}, entity_id=cid)])
    assert patched["applied"] == 1, patched
    assert client.get(f"{CAPTURES}/{cid}").json()["data"]["content"] == "改过了"

    deleted = push(client, [op("capture", "delete", entity_id=cid)])
    assert deleted["applied"] == 1, deleted
    assert client.get(f"{CAPTURES}/{cid}").status_code == 404

    changes = client.get(CHANGES, params={"since": 0}).json()["data"]["changes"]
    ops = [(c["entity_type"], c["entity_id"], c["op"]) for c in changes]
    assert ("capture", str(cid), "delete") in ops, "删除没进变更流 → 其它端永远删不掉"


# ── 冲突：通用 entity_id 键 ──────────────────────────────────────────────
def test_stale_capture_version_lands_in_sync_conflicts(client):
    created = push(client, [op("capture", payload={"content": "冲突靶子"})])
    cid = created["results"][0]["entity_id"]

    # 服务端先动一次，版本推到 2
    server = client.patch(f"{CAPTURES}/{cid}", json={"content": "服务端先改"}).json()["data"]
    assert server["version"] == 2

    stale = push(
        client,
        [op("capture", "update", payload={"content": "客户端旧改"}, entity_id=cid, base_version=1)],
    )
    assert (stale["conflicts"], stale["failures"]) == (1, 0), stale
    result = stale["results"][0]
    assert result["entity_id"] == cid, "冲突回传必须带通用 entity_id（客户端对账靠它）"
    assert result["error"]["code"] == "CAPTURE_VERSION_CONFLICT"

    conflicts = client.get(CONFLICTS).json()["data"]
    assert conflicts["open"] == 1
    assert conflicts["items"][0]["entity_type"] == "capture"
    assert conflicts["items"][0]["entity_id"] == str(cid)

    # 旧改没有覆盖服务端
    assert client.get(f"{CAPTURES}/{cid}").json()["data"]["content"] == "服务端先改"


# ── 边界：坏数据不连累整批 / 未知动作不假装成功 ──────────────────────────
def test_invalid_capture_fails_only_that_op(client):
    bad = op("capture", payload={"content": "   "})
    good = op("capture", payload={"content": "sync-该活下来"})
    result = push(client, [bad, good])
    assert (result["failures"], result["applied"]) == (1, 1), result
    assert result["results"][0]["error"]["code"] == "CAPTURE_CONTENT_REQUIRED"
    assert client.get(CAPTURES, params={"q": "sync-该活下来"}).json()["meta"]["total"] == 1


def test_cross_table_action_is_not_part_of_protocol(client):
    """D-19：capture 转任务/转资料只走 REST，协议里出现必须明确拒绝。"""
    created = push(client, [op("capture", payload={"content": "别在协议里转"})])
    cid = created["results"][0]["entity_id"]

    result = push(client, [op("capture", "file_to_task", entity_id=cid)])
    assert result["failures"] == 1
    assert result["results"][0]["error"]["code"] == "SYNC_OP_UNSUPPORTED"


def test_replay_with_client_uuid_recovers_entity_id(client):
    """create 时带了 client_uuid，重放 op 即使没有 entity_id 也要能找回原 id。"""
    local_ref = str(uuid.uuid4())
    create = op("capture", payload={"content": "回映射"}, client_uuid=local_ref)
    first = push(client, [create])
    cid = first["results"][0]["entity_id"]

    # 客户端「忘了」服务端 id 的重放（只有本地引用）——幂等命中后靠 client_uuid 定位
    replay = dict(create, entity_id=None)
    again = push(client, [replay])
    assert again["duplicates"] == 1
    assert again["results"][0]["entity_id"] == cid


# ── TD-36：material 标签的 sync 兼容 ───────────────────────────────────
def test_material_tags_via_sync_legacy_string_and_list(client):
    """升级前入队的离线 op 带逗号串 tags：push 必须收下并按新形态落关联表。"""
    created = push(
        client,
        [op("material", payload={"kind": "note", "title": "sync-带标签", "tags": " 旧甲 ,旧乙, 旧甲"})],
    )
    assert (created["applied"], created["failures"]) == (1, 0), created
    mid = created["results"][0]["entity_id"]
    got = client.get(f"{MATERIALS}/{mid}").json()["data"]
    assert got["tags"] == ["旧甲", "旧乙"], "legacy 逗号串未拆解/清洗"

    updated = push(client, [op("material", "update", payload={"tags": ["新标签"]}, entity_id=mid)])
    assert updated["applied"] == 1, updated
    assert client.get(f"{MATERIALS}/{mid}").json()["data"]["tags"] == ["新标签"]

    cleared = push(client, [op("material", "update", payload={"tags": []}, entity_id=mid)])
    assert cleared["applied"] == 1, cleared
    assert client.get(f"{MATERIALS}/{mid}").json()["data"]["tags"] == []