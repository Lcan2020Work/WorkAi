"""冲突详情 / 销账两端点（B6 / 工作中心 §四.12 D-12）。

锁三件事：
  - 两端内容**读得到**（`local_patch` / `server_snapshot` 自 M0-C 就在写，此前无读出口）；
  - **resolve 只销账不改实体**（§四.12 红线）——实体落定必须走 push，顺序错了要能看出来；
  - 归属与存在性都回 404 `SYNC_CONFLICT_NOT_FOUND`，不给别的 owner 端开洞。
"""

import uuid

PUSH = "/api/v1/sync/push"
CONFLICTS = "/api/v1/sync/conflicts"
TASKS = "/api/v1/tasks"


def new_op(**over):
    op = {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "create",
        "payload": {"title": "冲突-新建"},
    }
    op.update(over)
    return op


def push(client, ops, device="pytest"):
    resp = client.post(PUSH, json={"ops": ops, "device_id": device})
    assert resp.status_code == 200, f"push 整批不该非 200：{resp.status_code} {resp.text[:200]}"
    return resp.json()["data"]


def create_task(client, title="冲突-服务端建", **over):
    resp = client.post(TASKS, json={"title": title, **over})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]


def make_conflict(client, title="冲突-目标"):
    """造一条真实版本冲突（服务端先动 → 客户端拿旧 base_version push），返回 (task, conflict_id)。"""
    task = create_task(client, title)
    client.patch(
        f"{TASKS}/{task['id']}", json={"title": f"{title}-服务端改过", "base_version": task["version"]}
    )
    push(
        client,
        [
            new_op(
                op="update",
                entity_id=task["id"],
                base_version=task["version"],
                payload={"title": f"{title}-客户端旧改", "priority": "urgent"},
            )
        ],
    )
    got = client.get(CONFLICTS).json()["data"]
    assert got["open"] == 1, f"前置条件没造出冲突：{got}"
    return task, got["items"][0]["id"]


# ---------------- 详情：两端内容 ----------------
def test_conflict_detail_exposes_both_sides(client):
    task, cid = make_conflict(client)

    body = client.get(f"{CONFLICTS}/{cid}")
    assert body.status_code == 200, body.text
    data = body.json()["data"]
    assert data["id"] == cid
    assert data["entity_type"] == "task" and data["entity_id"] == str(task["id"])
    assert data["reason"] == "version_mismatch"
    assert data["base_version"] == task["version"]
    # 本地那一侧：字段级 patch（不是整行），字段级 diff 就靠它
    assert data["local_patch"] == {"title": "冲突-目标-客户端旧改", "priority": "urgent"}
    # 服务端那一侧：冲突发生那一刻的全量快照，version 仍是旧值（未被客户端覆盖）
    assert data["server_snapshot"]["title"] == "冲突-目标-服务端改过"
    assert data["server_snapshot"]["version"] == task["version"] + 1
    assert data["resolved_at"] is None and data["resolution"] is None


def test_conflict_detail_unknown_id_is_404(client):
    resp = client.get(f"{CONFLICTS}/999001")
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "SYNC_CONFLICT_NOT_FOUND"


def test_conflict_detail_of_other_owner_is_404(client):
    """归属隔离：`owner_id` 不匹配的行取不到（M4 多用户前的同一套过滤语义）。

    造行用 owner_id=NULL（模拟历史脏数据 / 未归属行）：FK 开着，随便填一个不存在的
    user id 会先撞 IntegrityError，反而测不到过滤本身。
    """
    from app.db.engine import session_scope
    from app.db.models import SyncConflict

    with session_scope() as session:
        foreign = SyncConflict(
            entity_type="task",
            entity_id="1",
            owner_id=None,
            reason="version_mismatch",
            local_patch={"title": "别人的改动"},
            server_snapshot={"title": "别人的服务端"},
        )
        session.add(foreign)
        session.flush()
        cid = int(foreign.id)

    resp = client.get(f"{CONFLICTS}/{cid}")
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "SYNC_CONFLICT_NOT_FOUND"
    assert client.get(CONFLICTS).json()["data"]["open"] == 0, "摘要与详情的归属过滤不一致"


# ---------------- 销账：只销账不改实体 ----------------
def test_resolve_closes_item_without_touching_entity(client):
    task, cid = make_conflict(client)

    resp = client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "remote"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"id": cid, "resolution": "remote"}

    # 服务端实体仍是「服务端改过」——resolve 不该顺手改数据（改数据是 push 的事）
    still = client.get(f"{TASKS}/{task['id']}").json()["data"]
    assert still["title"] == "冲突-目标-服务端改过"
    assert still["priority"] != "urgent"

    assert client.get(CONFLICTS).json()["data"]["open"] == 0
    assert still["version"] == task["version"] + 1, "销账不该 bump 版本（没写实体就没有变更）"


def test_resolved_conflict_is_still_readable_as_history(client):
    task, cid = make_conflict(client, "冲突-归档")
    client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "local"})

    # 摘要只列 open，已处理的从列表消失；详情仍取得到（审计留痕，TD-15 不是「删冲突」）
    assert client.get(CONFLICTS).json()["data"]["open"] == 0
    data = client.get(f"{CONFLICTS}/{cid}").json()["data"]
    assert data["resolution"] == "local" and data["resolved_at"]
    assert data["local_patch"]["title"] == "冲突-归档-客户端旧改"
    assert client.get(f"{TASKS}/{task['id']}").json()["data"]["title"] == "冲突-归档-服务端改过"


def test_resolve_replay_is_idempotent(client):
    """客户端可能在 push applied 与 resolve 之间崩溃 → 重放 resolve 必须能收敛，不该报错。"""
    _, cid = make_conflict(client, "冲突-重放")
    for _ in range(2):
        resp = client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "merged"})
        assert resp.status_code == 200, resp.text
    assert client.get(CONFLICTS).json()["data"]["open"] == 0


def test_resolve_rejects_unknown_resolution(client):
    _, cid = make_conflict(client, "冲突-非法值")
    resp = client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "keep_both"})
    assert resp.status_code == 422, "四值之外的 resolution 必须当场拒绝（单条路径没有重放死循环风险）"
    assert client.get(CONFLICTS).json()["data"]["open"] == 1, "被拒的调用不该已经把账销了"


def test_resolve_unknown_conflict_is_404(client):
    resp = client.post(f"{CONFLICTS}/999001/resolve", json={"resolution": "local"})
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "SYNC_CONFLICT_NOT_FOUND"


# ---------------- 收口回环：先 push applied，再 resolve ----------------
def test_merged_roundtrip_lands_entity_then_closes_conflict(client):
    """§四.12 规定的完整顺序：取详情 → 字段级 merge → push（服务端当前版）→ resolve('merged')。"""
    task, cid = make_conflict(client, "冲突-合并")
    local = client.get(f"{CONFLICTS}/{cid}").json()["data"]

    # merge 语义：逐字段选边（title 留服务端的，priority 用客户端的）
    patch = {"title": local["server_snapshot"]["title"], "priority": local["local_patch"]["priority"]}
    server_version = local["server_snapshot"]["version"]

    result = push(
        client, [new_op(op="update", entity_id=task["id"], base_version=server_version, payload=patch)]
    )
    assert (result["applied"], result["conflicts"]) == (1, 0), result["results"]

    assert client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "merged"}).status_code == 200

    got = client.get(f"{TASKS}/{task['id']}").json()["data"]
    assert got["title"] == "冲突-合并-服务端改过" and got["priority"] == "urgent"
    assert client.get(CONFLICTS).json()["data"]["open"] == 0

    # 变更流里有且只有这次 merged 写（字段级 patch，不是整行覆盖）
    changes = client.get("/api/v1/sync/changes", params={"since": 0}).json()["data"]["changes"]
    mine = [c for c in changes if c["entity_id"] == str(task["id"]) and c["op"] == "update"]
    assert [c["patch"] for c in mine][-1] == {"priority": "urgent"}, (
        "merged 写把未变更的 title 也记进来了，增量应用端会重复覆盖"
    )
