"""计时/子任务切 /tasks 的回归网（B5，工作中心 §四.11 / D-9 / TD-30 / TD-32）。

锁四件事：
  - TaskOut 露出 started_at/ended_at（TD-30：退回不露出的写法，回环断言红）；
  - 计时语义与 legacy TD-29 同式（max(1, round)、started_at 保留、负值兜底）；
  - sync 五新 op 逐条独立事务 + 幂等（D-9：坏 op 不连累整批）；
  - 桥共存守卫（TD-32：legacy 写不得清掉新 API 子任务）。
"""

import json
import uuid

from app.db import repository as repo
from app.db.models import API_SUBTASK_ORDER_BASE
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service
from app.services import log_bridge

TASKS = "/api/v1/tasks"
PUSH = "/api/v1/sync/push"
CHANGES = "/api/v1/sync/changes"

T0 = "2026-12-04T10:00:00"
T10 = "2026-12-04T10:10:00"


def mk_task(client, title="b5-计时子任务", **over):
    resp = client.post(TASKS, json={"title": title, **over})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]


def get_task(client, tid):
    resp = client.get(f"{TASKS}/{tid}")
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def push(client, ops, device="pytest-b5"):
    resp = client.post(PUSH, json={"ops": ops, "device_id": device})
    assert resp.status_code == 200, f"push 整批不该非 200：{resp.text[:200]}"
    return resp.json()["data"]


def new_op(**over):
    op = {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "create",
        "payload": {"title": "b5-push"},
    }
    op.update(over)
    return op


# ---------------- 计时：回环 + 露字段（TD-30） ----------------
def test_timer_roundtrip_exposes_started_and_ended(client):
    task = mk_task(client)
    tid = task["id"]

    started = client.post(f"{TASKS}/{tid}/timer/start", json={"at": T0}).json()["data"]
    assert started["started_at"] == T0, "TaskOut 没露 started_at（TD-30 回归）"
    assert started["ended_at"] is None
    assert started["version"] == task["version"] + 1

    stopped = client.post(f"{TASKS}/{tid}/timer/stop", json={"at": T10}).json()["data"]
    assert stopped["spent_min"] == 10, "时长不是 max(1, round(秒/60))（TD-29 同式）"
    assert stopped["ended_at"] == T10
    assert stopped["started_at"] == T0, "stop 清了 started_at——与桥 sticky 语义相悖"

    # GET 也必须露出（response_model 静默过滤是 TD-30 的根因）
    got = get_task(client, tid)
    assert got["started_at"] == T0 and got["ended_at"] == T10


def test_timer_stop_without_start_is_422(client):
    task = mk_task(client)
    resp = client.post(f"{TASKS}/{task['id']}/timer/stop", json={})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "TASK_TIMER_NOT_RUNNING"


def test_timer_stop_twice_is_422(client):
    task = mk_task(client)
    tid = task["id"]
    client.post(f"{TASKS}/{tid}/timer/start", json={"at": T0})
    client.post(f"{TASKS}/{tid}/timer/stop", json={"at": T10})
    resp = client.post(f"{TASKS}/{tid}/timer/stop", json={"at": T10})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "TASK_TIMER_NOT_RUNNING"


def test_timer_start_while_running_is_noop(client):
    """离线重放乱序不得覆盖起始时间：计时中再 start 是幂等 no-op。"""
    task = mk_task(client)
    tid = task["id"]
    first = client.post(f"{TASKS}/{tid}/timer/start", json={"at": T0}).json()["data"]
    again = client.post(f"{TASKS}/{tid}/timer/start", json={"at": T10}).json()["data"]
    assert again["started_at"] == T0, "计时中 start 重置了起始时间"
    assert again["version"] == first["version"], "no-op 白涨了版本"


def test_timer_idempotency_key_replay(client):
    task = mk_task(client)
    tid = task["id"]
    key = str(uuid.uuid4())
    headers = {"Idempotency-Key": key}
    first = client.post(f"{TASKS}/{tid}/timer/start", json={"at": T0}, headers=headers).json()["data"]
    replay = client.post(f"{TASKS}/{tid}/timer/start", json={"at": T10}, headers=headers).json()["data"]
    assert replay["version"] == first["version"], "同键重放又生效了一次"
    assert replay["started_at"] == T0


def test_timer_negative_duration_clamps_to_one(client):
    task = mk_task(client)
    tid = task["id"]
    client.post(f"{TASKS}/{tid}/timer/start", json={"at": T10})
    stopped = client.post(f"{TASKS}/{tid}/timer/stop", json={"at": T0}).json()["data"]
    assert stopped["spent_min"] == 1, "时钟回拨算出负时长，没兜底成 1 分钟"


def test_timer_aware_at_normalized_to_naive_utc(client):
    task = mk_task(client)
    resp = client.post(f"{TASKS}/{task['id']}/timer/start", json={"at": "2026-12-04T18:00:00+08:00"}).json()[
        "data"
    ]
    assert resp["started_at"] == T0, "aware 串没归一成 naive UTC（ADR-011）"


def test_timer_missing_task_is_404(client):
    resp = client.post(f"{TASKS}/999001/timer/start", json={})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "TASK_NOT_FOUND"


# ---------------- 子任务：CRUD + 变更流 ----------------
def test_subtask_crud_roundtrip(client):
    task = mk_task(client)
    tid = task["id"]

    added = client.post(f"{TASKS}/{tid}/subtasks", json={"title": "写方案"})
    assert added.status_code == 201, added.text
    body = added.json()["data"]
    assert len(body["subtasks"]) == 1
    sub = body["subtasks"][0]
    assert sub["sort_order"] >= API_SUBTASK_ORDER_BASE, "新 API 行没进隔离键空间（TD-32）"
    assert body["version"] == task["version"] + 1
    sid = sub["id"]

    toggled = client.patch(f"{TASKS}/{tid}/subtasks/{sid}", json={"done": True}).json()["data"]
    assert toggled["subtasks"][0]["done"] is True
    renamed = client.patch(f"{TASKS}/{tid}/subtasks/{sid}", json={"title": "评审"}).json()["data"]
    assert renamed["subtasks"][0]["title"] == "评审"
    assert renamed["subtasks"][0]["done"] is True, "改标题把 done 顺手清了"

    removed = client.delete(f"{TASKS}/{tid}/subtasks/{sid}").json()["data"]
    assert removed["subtasks"] == []

    # 聚合变更必须进变更流（与桥同款 patch={"subtasks":[...]}），否则对端看不到
    changes = client.get(CHANGES, params={"since": 0}).json()["data"]["changes"]
    mine = [c for c in changes if c["entity_id"] == str(tid)]
    assert any("subtasks" in json.dumps(c, ensure_ascii=False) for c in mine), (
        "子任务变更没进 change_log，同步端永远看不到"
    )


def test_subtask_empty_title_is_422_with_code(client):
    task = mk_task(client)
    resp = client.post(f"{TASKS}/{task['id']}/subtasks", json={"title": "   "})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "SUBTASK_TITLE_REQUIRED"


def test_subtask_not_found_is_404_with_code(client):
    task = mk_task(client)
    tid = task["id"]
    for resp in (
        client.patch(f"{TASKS}/{tid}/subtasks/999001", json={"done": True}),
        client.delete(f"{TASKS}/{tid}/subtasks/999001"),
    ):
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "SUBTASK_NOT_FOUND"


def test_subtask_idempotency_key_replay(client):
    task = mk_task(client)
    tid = task["id"]
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    first = client.post(f"{TASKS}/{tid}/subtasks", json={"title": "只应有一条"}, headers=headers).json()[
        "data"
    ]
    replay = client.post(f"{TASKS}/{tid}/subtasks", json={"title": "只应有一条"}, headers=headers).json()[
        "data"
    ]
    assert len(replay["subtasks"]) == 1, "同键重放建出了第二条子任务"
    assert replay["version"] == first["version"]


# ---------------- sync 五新 op（D-9） ----------------
def test_push_new_ops_roundtrip_and_replay(client):
    created = push(client, [new_op(payload={"title": "b5-push-全链"})])
    tid = created["results"][0]["entity_id"]

    ops = [
        new_op(op="timer_start", entity_id=tid, payload={"at": T0}),
        new_op(op="timer_stop", entity_id=tid, payload={"at": T10}),
        new_op(op="subtask_add", entity_id=tid, payload={"title": "push-子任务"}),
    ]
    result = push(client, ops)
    assert (result["applied"], result["failures"]) == (3, 0), result["results"]
    sid = result["results"][2]["details"]["subtask_id"]
    assert sid, "subtask_add 没回带 subtask_id，客户端无法回填"

    follow = push(
        client,
        [
            new_op(op="subtask_update", entity_id=tid, payload={"subtask_id": sid, "done": True}),
            new_op(op="subtask_delete", entity_id=tid, payload={"subtask_id": sid}),
        ],
    )
    assert follow["applied"] == 2

    got = get_task(client, tid)
    assert got["spent_min"] == 10
    assert got["started_at"] == T0 and got["ended_at"] == T10
    assert got["subtasks"] == []

    replay = push(client, ops)
    assert (replay["applied"], replay["duplicates"]) == (0, 3), "新 op 重放不是 duplicate"


def test_push_timer_stop_not_running_fails_only_that_op(client):
    task = mk_task(client)
    result = push(
        client,
        [
            new_op(op="timer_stop", entity_id=task["id"], payload={"at": T0}),
            new_op(payload={"title": "b5-别被我连累"}),
        ],
    )
    assert (result["failures"], result["applied"]) == (1, 1)
    assert result["results"][0]["error"]["code"] == "TASK_TIMER_NOT_RUNNING"


def test_push_subtask_without_subtask_id_fails(client):
    task = mk_task(client)
    result = push(client, [new_op(op="subtask_update", entity_id=task["id"], payload={"done": True})])
    assert result["results"][0]["status"] == "failed"
    assert result["results"][0]["error"]["code"] == "SYNC_OP_TARGET_MISSING"


def test_push_timer_uses_client_timestamp_not_server_time(client):
    """离线入队捕获的 at 必须被尊重：重放用服务器时间会让离线计时系统性错。"""
    task = mk_task(client)
    push(client, [new_op(op="timer_start", entity_id=task["id"], payload={"at": T0})])
    got = get_task(client, task["id"])
    assert got["started_at"] == T0


# ---------------- 桥共存守卫（TD-32，service 层） ----------------
def test_bridge_does_not_wipe_api_subtasks(db, owner_id):
    """桥接任务上：新 API 子任务 + legacy 子任务共存，任一 legacy 写不得清掉 API 行。

    退回无守卫的全量对账（键不命中即删）可复现本例红——API 行被静默清掉。
    """
    log_id = repo.add_log("b5-桥共存", "doing")
    repo.add_subtask(log_id, "legacy-子任务")
    key = log_bridge.legacy_key(log_id)

    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(key, owner_id)
        task_service.add_subtask(uow, owner_id, task.id, "api-子任务")
        tid = task.id

    # legacy 侧再写一次（触发桥的全量对账）
    repo.update_log(log_id, title="b5-桥共存-改过")

    with UnitOfWork() as uow:
        task = uow.tasks.get(tid, owner_id)
        titles = {s.title: s.sort_order for s in task.subtasks}
    assert "legacy-子任务" in titles, "桥把自己的行删了（守卫误伤）"
    assert "api-子任务" in titles, "legacy 写清掉了新 API 子任务（TD-32 回归）"
    assert titles["api-子任务"] >= API_SUBTASK_ORDER_BASE
    assert titles["legacy-子任务"] < API_SUBTASK_ORDER_BASE


def test_bridge_still_removes_deleted_legacy_subtask(db, owner_id):
    """守卫只保护 API 键空间：legacy 行删了，桥仍要传导删除（不能因守卫漏删）。"""
    log_id = repo.add_log("b5-桥删legacy", "doing")
    sub = repo.add_subtask(log_id, "legacy-待删")
    key = log_bridge.legacy_key(log_id)
    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(key, owner_id)
        task_service.add_subtask(uow, owner_id, task.id, "api-留下")
        tid = task.id

    repo.delete_subtask(sub)

    with UnitOfWork() as uow:
        task = uow.tasks.get(tid, owner_id)
        titles = [s.title for s in task.subtasks]
    assert titles == ["api-留下"], "legacy 删除没传导，或 API 行被误删"
