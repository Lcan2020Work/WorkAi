"""`POST /sync/push` 的防丢数据用例（M0-B 首批）。

锁的是 DOMAIN-MODEL §五 的七条不变式里最容易回归的几条：
  - 整批永远 200，**绝不因一条坏数据 4xx**（客户端重放才不会进死循环）；
  - 同一 `client_op_id` 重放结果等价于一次；
  - 版本不符既不覆盖也不丢弃，必须落 `sync_conflicts`；
  - 删除产生墓碑而不是消失。
"""

import uuid

PUSH = "/api/v1/sync/push"
CHANGES = "/api/v1/sync/changes"
CONFLICTS = "/api/v1/sync/conflicts"
TASKS = "/api/v1/tasks"


def new_op(**over):
    op = {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "create",
        "payload": {"title": "push-新建", "status": "doing"},
    }
    op.update(over)
    return op


def push(client, ops, device="pytest"):
    resp = client.post(PUSH, json={"ops": ops, "device_id": device})
    assert resp.status_code == 200, f"push 整批不该非 200：{resp.status_code} {resp.text[:200]}"
    return resp.json()["data"]


def create_task(client, title="push-服务端建", **over):
    resp = client.post(TASKS, json={"title": title, **over})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]


# ---------------- 不变式 1/2：应用 + 幂等重放 ----------------
def test_push_create_then_replay_is_duplicate(client):
    op = new_op(client_uuid="local-ref-1")
    first = push(client, [op])
    assert (first["applied"], first["duplicates"], first["failures"]) == (1, 0, 0)
    task_id = first["results"][0]["entity_id"]
    assert first["results"][0]["ref_uuid"] is None  # 只有带 ref_uuid 的才回带引用

    again = push(client, [op])
    assert (again["applied"], again["duplicates"]) == (0, 1), "重放又生效了一次 → 断网重连会成堆重复"
    assert again["results"][0]["entity_id"] == task_id, "重放没回原来的实体 id，客户端无法回填"

    listing = client.get(TASKS, params={"keyword": "push-新建"}).json()
    assert len(listing["data"]) == 1


def test_same_batch_duplicate_client_op_id_only_applies_once(client):
    cid = str(uuid.uuid4())
    result = push(client, [new_op(client_op_id=cid), new_op(client_op_id=cid)])
    assert (result["applied"], result["duplicates"]) == (1, 1)


# ---------------- 不变式 6：一条坏数据不连累整批 ----------------
def test_invalid_payload_fails_only_that_op(client):
    bad = new_op(payload={"title": ""})  # title 必填，校验不过
    good = new_op(payload={"title": "push-该活下来"})
    result = push(client, [bad, good])

    assert (result["failures"], result["applied"]) == (1, 1), "坏数据回退了整批（客户端会重放到天荒地老）"
    assert result["results"][0]["error"]["code"] == "SYNC_OP_INVALID"
    # 好那条必须真的落库，而不是只在响应里说 applied
    assert client.get(TASKS, params={"keyword": "push-该活下来"}).json()["data"]


def test_unsupported_entity_and_op_fail_instead_of_422(client):
    """poison pill 回归网：未接入的 entity/op 曾经让 pydantic 直接 422 整批，
    客户端既不敢丢也永远发不出去（丢了=丢数据）。现在必须逐条 failed。"""
    result = push(
        client,
        [
            new_op(entity="log", payload={"title": "旧记录"}),
            new_op(op="archive", entity_id=1),
            new_op(payload={"title": "push-别被我连累"}),
        ],
    )
    by_status = [r["status"] for r in result["results"]]
    assert by_status == ["failed", "failed", "applied"]
    assert result["results"][0]["error"]["code"] == "SYNC_ENTITY_UNSUPPORTED"
    assert result["results"][1]["error"]["code"] == "SYNC_OP_UNSUPPORTED"
    assert client.get(TASKS, params={"keyword": "push-别被我连累"}).json()["data"], (
        "同批好数据被连累，说明又退回了整批拒绝"
    )


# ---------------- 不变式 3：版本不符既不覆盖也不丢弃 ----------------
def test_stale_base_version_becomes_conflict_and_persists(client):
    task = create_task(client, "push-冲突")
    tid = task["id"]

    # 先把服务端版本推到 2
    r = client.patch(
        f"{TASKS}/{tid}", json={"title": "push-冲突-服务端改过", "base_version": task["version"]}
    )
    server_version = r.json()["data"]["version"]

    result = push(
        client,
        [new_op(op="update", entity_id=tid, base_version=1, payload={"title": "push-冲突-客户端旧改"})],
    )
    assert (result["conflicts"], result["failures"], result["applied"]) == (1, 0, 0), (
        "冲突不能记成 failed，否则客户端会当成普通失败重试覆盖"
    )
    got = client.get(CONFLICTS).json()["data"]
    assert got["open"] == 1
    assert got["items"][0]["entity_id"] == str(tid)

    # 服务端数据没有被旧改动覆盖
    assert client.get(f"{TASKS}/{tid}").json()["data"]["version"] == server_version


def test_conflict_survives_even_though_op_transaction_rolled_back(client):
    """冲突记录走独立短事务：外层 UoW 回滚后它必须还在（否则又变回静默丢数据）。"""
    task = create_task(client, "push-回滚不丢冲突")
    create_task(client, "push-服务端先动")
    client.patch(
        f"{TASKS}/{task['id']}", json={"title": "push-服务端先动过", "base_version": task["version"]}
    )

    push(client, [new_op(op="update", entity_id=task["id"], base_version=1, payload={"title": "旧改"})])

    assert client.get(f"{TASKS}/{task['id']}").json()["data"]["title"] == "push-服务端先动过"
    assert client.get(CONFLICTS).json()["data"]["open"] == 1


# ---------------- 不变式 4：删除是墓碑而不是消失 ----------------
def test_push_delete_writes_tombstone_into_change_stream(client):
    task = create_task(client, "push-删除墓碑")
    result = push(client, [new_op(op="delete", entity_id=task["id"])])
    assert result["applied"] == 1

    changes = client.get(CHANGES, params={"since": 0}).json()["data"]["changes"]
    ops = [(c["entity_id"], c["op"]) for c in changes]
    assert (str(task["id"]), "delete") in ops, "删除没进变更流 → 其它端永远删不掉"
    assert client.get(f"{TASKS}/{task['id']}").status_code == 404  # 软删后默认不可见


def test_missing_target_fails_without_killing_batch(client):
    good = new_op(payload={"title": "push-目标缺失也不连累"})
    result = push(client, [new_op(op="update", entity_id=999001, payload={"title": "x"}), good])
    assert result["results"][0]["status"] == "failed"
    assert result["applied"] == 1


# ---------------- focus 语义：累加而不是覆盖 ----------------
def test_push_focus_accumulates(client):
    task = create_task(client, "push-专注")
    push(client, [new_op(op="focus", entity_id=task["id"], minutes=30)])
    push(client, [new_op(op="focus", entity_id=task["id"], minutes=45, kind="timer")])

    got = client.get(f"{TASKS}/{task['id']}").json()["data"]
    assert got["spent_min"] == 75, "focus 覆盖而非累加，工时统计会偏小"


# ---------------- 游标单调：push 之后必须能拉到 ----------------
def test_server_cursor_monotonic_after_push(client):
    before = client.get("/api/v1/sync/state").json()["data"]["server_cursor"]
    result = push(client, [new_op(), new_op(payload={"title": "push-第二条"})])
    assert result["server_cursor"] > before

    pulled = client.get(CHANGES, params={"since": before}).json()["data"]
    assert pulled["next_cursor"] >= result["server_cursor"]
    assert len(pulled["changes"]) == 2, "业务写与 change_log 不同事务 → 增量拉取漏数据"


def test_batch_limit_is_enforced_without_data_loss(client):
    """超过 200 条/批属于协议违约：必须明确拒绝（422）而不是悄悄截断。"""
    resp = client.post(PUSH, json={"ops": [new_op() for _ in range(201)]})
    assert resp.status_code == 422, "截断式接收会让客户端以为全部成功，实际丢数据"


def test_batch_of_fifty_applied_once_and_replay_clean(client):
    """M0 红线用例 1 的自动化版：50 条批量 → 全在、无重复；整批重发 → 全是 duplicate。"""
    ops = [new_op(payload={"title": f"push-批量-{i}"}) for i in range(50)]
    first = push(client, ops)
    assert first["applied"] == 50 and first["failures"] == 0

    replay = push(client, ops)
    assert replay["applied"] == 0 and replay["duplicates"] == 50

    listing = client.get(TASKS, params={"keyword": "push-批量-", "size": 200}).json()
    titles = [t["title"] for t in listing["data"]]
    assert len(titles) == 50 and len(set(titles)) == 50
