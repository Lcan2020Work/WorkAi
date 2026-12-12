"""TD-18 收口：`time_entries` 明细写入的回归网（2026-12-12）。

锁五件事（此前全部无断言，重构把明细写丢了也没人发现）：
  - HTTP `POST /tasks/{id}/focus` 落一条明细（kind 参数化、minutes、day 本地日）；
  - HTTP `POST /tasks/{id}/timer/stop` 落一条 `kind="timer"` 明细（带起止时间戳）；
  - sync push `focus` op 与 HTTP 同源（`task_service.add_focus`），同样落明细；
  - 同 `Idempotency-Key` 重放 focus 不重复记账（spent_min 与明细都只加一次）；
  - 软删任务不清明细——软删是「看不见」不是「不存在」，明细要留给审计/回放。
"""

import sqlite3
import uuid

from app.core import clock

TASKS = "/api/v1/tasks"
PUSH = "/api/v1/sync/push"

T0 = "2026-12-04T10:00:00"
T10 = "2026-12-04T10:10:00"


def mk_task(client, title="td18-明细", **over):
    resp = client.post(TASKS, json={"title": title, **over})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]


def entries_of(db_file, task_id):
    """直连临时库读明细（不经 ORM，防「ORM 看到但库里没有」的假绿）。"""
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM time_entries WHERE task_id = ? ORDER BY id", (task_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def today_iso():
    return clock.local_today().isoformat()


# ---------------- HTTP focus ----------------
def test_focus_http_writes_entry(client, db_file):
    task = mk_task(client)
    tid = task["id"]

    resp = client.post(f"{TASKS}/{tid}/focus", params={"minutes": 25})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["spent_min"] == 25

    entries = entries_of(db_file, tid)
    assert len(entries) == 1, "focus 没落 time_entries 明细（TD-18 回归）"
    entry = entries[0]
    assert entry["kind"] == "focus"
    assert entry["minutes"] == 25
    assert entry["day"] == today_iso(), "day 没走 clock.local_today()（TD-26 口径）"


def test_focus_kind_param_propagates(client, db_file):
    """kind 是透传参数（timer/focus/pomodoro/manual），不是写死的常量。"""
    task = mk_task(client)
    client.post(f"{TASKS}/{task['id']}/focus", params={"minutes": 30, "kind": "pomodoro"})
    entries = entries_of(db_file, task["id"])
    assert [e["kind"] for e in entries] == ["pomodoro"]


def test_focus_idempotency_key_replay(client, db_file):
    """同键重放（网络超时重试的真实场景）不得再记一次——前端每次聚焦都带 UUID 键。"""
    task = mk_task(client)
    tid = task["id"]
    headers = {"Idempotency-Key": str(uuid.uuid4())}

    first = client.post(f"{TASKS}/{tid}/focus", params={"minutes": 25}, headers=headers)
    assert first.status_code == 200, first.text
    replay = client.post(f"{TASKS}/{tid}/focus", params={"minutes": 25}, headers=headers)
    assert replay.status_code == 200, replay.text

    got = client.get(f"{TASKS}/{tid}").json()["data"]
    assert got["spent_min"] == 25, "同键重放又把时长加了一遍（幂等缺失）"
    assert len(entries_of(db_file, tid)) == 1, "同键重放写入了第二条明细"


# ---------------- HTTP 计时器 ----------------
def test_timer_stop_writes_entry(client, db_file):
    task = mk_task(client)
    tid = task["id"]
    client.post(f"{TASKS}/{tid}/timer/start", json={"at": T0})
    client.post(f"{TASKS}/{tid}/timer/stop", json={"at": T10})

    entries = entries_of(db_file, tid)
    assert len(entries) == 1, "timer stop 没落 time_entries 明细（TD-18 回归）"
    entry = entries[0]
    assert entry["kind"] == "timer"
    assert entry["minutes"] == 10, "明细时长与 spent_min 口径不一致（max(1, round) 同式）"
    assert str(entry["started_at"]).startswith("2026-12-04 10:00")
    assert str(entry["ended_at"]).startswith("2026-12-04 10:10")
    assert entry["day"] == today_iso()


# ---------------- sync push 同源 ----------------
def test_sync_focus_op_writes_entry(client, db_file):
    task = mk_task(client)
    op = {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "focus",
        "entity_id": task["id"],
        "minutes": 30,
    }
    resp = client.post(PUSH, json={"ops": [op], "device_id": "pytest-td18"})
    assert resp.status_code == 200, resp.text
    results = resp.json()["data"]["results"]
    assert results[0]["status"] == "applied", results

    entries = entries_of(db_file, task["id"])
    assert len(entries) == 1, "sync focus op 没落明细（应与 HTTP 同源）"
    assert entries[0]["minutes"] == 30 and entries[0]["kind"] == "focus"


# ---------------- 软删不清明细 ----------------
def test_soft_delete_keeps_time_entries(client, db_file):
    task = mk_task(client)
    tid = task["id"]
    client.post(f"{TASKS}/{tid}/focus", params={"minutes": 15})
    assert client.delete(f"{TASKS}/{tid}").status_code == 200

    assert len(entries_of(db_file, tid)) == 1, "软删把明细连带清了——审计/回放语义被破坏"