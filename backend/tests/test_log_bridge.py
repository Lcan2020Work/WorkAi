"""双写桥的防丢数据用例（M0-B 首批）。

这些断言锁的是需求 13 的服务端半边：`/logs` 写进去的东西必须同时出现在
`tasks` + `change_log`，否则同步协议看到的世界是空的，跨设备/线上就是丢数据。

为什么在 service 层测而不是只靠 HTTP 冒烟：`scripts/smoke_api.py` 直连**生产库**，
能验证链路但不能反复跑（会留痕、会被并发干扰）。真正的回归网必须能在空库上跑一万次。
"""

from datetime import date

import pytest
from sqlalchemy import select

from app.db import repository as repo
from app.db.models import ChangeLog, Task
from app.db.uow import UnitOfWork
from app.services import log_bridge


# ---------------- 断言助手：一律在会话内取纯值，避免出会话后惰性加载失败 ----------------
def snapshot(log_id: int, owner_id: int) -> dict | None:
    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(log_bridge.legacy_key(log_id), owner_id)
        if task is None:
            return None
        return {
            "id": task.id,
            "title": task.title,
            "status": task.status,
            "priority": task.priority,
            "work_date": task.work_date,
            "spent_min": task.spent_min,
            "version": task.version,
            "deleted_at": task.deleted_at,
            "project_id": task.project_id,
            "tags": list(task.tags),
            "subtasks": sorted((s.title, bool(s.done), s.sort_order) for s in task.subtasks),
        }


def change_ops(entity_id: int | None = None) -> list[tuple[str, str]]:
    with UnitOfWork() as uow:
        stmt = select(ChangeLog.op, ChangeLog.device_id).order_by(ChangeLog.id.asc())
        if entity_id is not None:
            stmt = stmt.where(ChangeLog.entity_id == str(entity_id))
        return [(row[0], row[1]) for row in uow.session.execute(stmt).all()]


def raw_log(title: str) -> int:
    """绕过桥接挂钩直接写旧表，用来制造「有 log 没 task」的漂移。"""
    conn = repo.get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO log_entries (date, title, type, detail, project, priority, tags)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (repo.today_str(), title, "doing", "", "", "normal", "[]"),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


# ---------------- 1. 写入必须进 change_log（否则同步看不到） ----------------
def test_add_log_bridges_into_task_and_change_log(db, owner_id):
    log_id = repo.add_log("桥接-新建", "done", detail="正文", project="Alpha", tags=["k1", "k2"])

    snap = snapshot(log_id, owner_id)
    assert snap is not None, "旧记录没有桥接成 task，同步端将永远看不到这条"
    assert snap["title"] == "桥接-新建"
    assert snap["status"] == "done"  # type → status 映射与 0002 同口径
    assert snap["work_date"] == date.today()
    assert snap["tags"] == ["k1", "k2"]
    assert snap["project_id"] is not None, "project 字符串没有落成 projects 外键"
    # 桥接写入必须带设备标记，便于与前端 push 的变更区分来源
    assert change_ops(snap["id"]) == [("create", log_bridge.BRIDGE_DEVICE)]


def test_unmapped_type_falls_back_to_todo(db, owner_id):
    """`log_entries.type` 有 CHECK 约束（只允许五个值），所以进不到库里的脏值
    只会来自旧备份 / 直接改库。映射不到时必须兜底 todo而不是抛错中断桥接。"""
    assert log_bridge.STATUS_MAP["note"] == "note"
    assert snapshot(repo.add_log("桥接-note", "note"), owner_id)["status"] == "note"

    fields = log_bridge.desired_fields({"id": 1, "title": "脏数据", "type": "乱写的", "date": "2026-12-01"})
    assert fields["status"] == "todo"
    # 旧库里出现过 date 为空 / 格式不对的行，不能把 None 直塞 NOT NULL 列
    assert (
        log_bridge.desired_fields({"id": 2, "title": "无日期", "type": "doing", "date": ""})["work_date"]
        == date.today()
    )
    assert (
        log_bridge.desired_fields({"id": 3, "title": "坏日期", "type": "doing", "date": "不是日期"})[
            "work_date"
        ]
        == date.today()
    )


# ---------------- 2. 幂等：重放不得产生第二条，也不得白涨版本 ----------------
def test_sync_log_is_idempotent(db, owner_id):
    log_id = repo.add_log("桥接-幂等", "doing")
    first = snapshot(log_id, owner_id)

    assert log_bridge.sync_log(log_id) == "unchanged"
    assert log_bridge.sync_log(log_id) == "unchanged"

    again = snapshot(log_id, owner_id)
    assert again["id"] == first["id"], "重跑桥接产生了第二条 task"
    assert again["version"] == first["version"], "内容没变却涨了版本（会让对端误判为冲突）"
    assert len(change_ops(first["id"])) == 1, "重复桥接写了多条 change_log"


def test_repeated_write_with_same_values_does_not_bump_version(db, owner_id):
    """`update_log` 每次都真写旧表，桥接必须先 diff——否则「保存但没改」也会计一次冲突版本。"""
    log_id = repo.add_log("桥接-原地保存", "doing", detail="同一段正文")
    v0 = snapshot(log_id, owner_id)["version"]

    repo.update_log(log_id, title="桥接-原地保存", detail="同一段正文")
    snap = snapshot(log_id, owner_id)
    assert snap["version"] == v0
    assert [op for op, _ in change_ops(snap["id"])] == ["create"], "无变化的重复写留下了变更流"


# ---------------- 3. 变更必须传导 ----------------
def test_update_and_focus_propagate(db, owner_id):
    log_id = repo.add_log("桥接-改状态", "todo")
    repo.update_log(log_id, type="done", priority="urgent")
    repo.add_focus(log_id, 25)

    snap = snapshot(log_id, owner_id)
    assert snap["status"] == "done"
    assert snap["priority"] == "urgent"
    assert snap["spent_min"] == 25, "专注时长没同步，总览与同步端数字会不一致"
    assert [op for op, _ in change_ops(snap["id"])] == ["create", "update", "update"]


def test_subtasks_bridge_and_removal(db, owner_id):
    log_id = repo.add_log("桥接-子任务", "doing")
    sub_a = repo.add_subtask(log_id, "写方案")
    sub_b = repo.add_subtask(log_id, "评审")
    repo.update_subtask(sub_b, done=True)

    snap = snapshot(log_id, owner_id)
    assert snap["subtasks"] == sorted([("写方案", False, sub_a), ("评审", True, sub_b)]), (
        "sort_order 必须存旧 subtasks.id，否则重跑桥接会翻倍"
    )

    repo.delete_subtask(sub_a)
    assert [s[0] for s in snapshot(log_id, owner_id)["subtasks"]] == ["评审"]


# ---------------- 4. 删除必须是墓碑，不能是消失 ----------------
def test_delete_log_produces_tombstone_not_hard_delete(db, owner_id):
    log_id = repo.add_log("桥接-删除", "doing")
    task_id = snapshot(log_id, owner_id)["id"]

    assert repo.delete_log(log_id) is True

    with UnitOfWork() as uow:
        row = uow.session.execute(select(Task.deleted_at, Task.version).where(Task.id == task_id)).first()
    assert row is not None, "task 被硬删了——下游端再也收不到删除通知"
    assert row[0] is not None, "旧记录删除后 task 未软删"
    assert ("delete", log_bridge.BRIDGE_DEVICE) in change_ops(task_id)


def test_removed_log_does_not_come_back_on_resync(db, owner_id):
    """墓碑必须被认账：否则启动自愈会把已删数据「复活」成 missing 再桥一遍。"""
    log_id = repo.add_log("桥接-删后自愈", "doing")
    repo.delete_log(log_id)
    task_id = snapshot(log_id, owner_id)["id"]  # get_by_client_uuid 不排除软删，仍能取到

    before = change_ops(task_id)
    log_bridge.resync_links()
    assert change_ops(task_id) == before, "resync_links 复活或重复桥接了已删除的记录"
    assert log_id not in log_bridge.drift()["missing"]


# ---------------- 5. 桥接失败绝不能污染用户这次操作 ----------------
def test_bridge_failure_keeps_user_write_and_is_recoverable(db, owner_id, monkeypatch):
    boom = RuntimeError("桥接自己炸了")

    def fake_sync(_log_id):
        raise boom

    monkeypatch.setattr(log_bridge, "sync_log", fake_sync)
    log_id = repo.add_log("桥接-失败不影响主写", "doing")  # 不该抛
    assert repo.get_log(log_id)["title"] == "桥接-失败不影响主写"

    assert log_id in log_bridge.drift()["missing"], "桥接失败后漂移检测必须能发现缺口"

    monkeypatch.undo()
    log_bridge.resync_links()
    assert snapshot(log_id, owner_id) is not None, "启动自愈没能补上桥接缺口"


# ---------------- 6. 漂移检测与自愈 ----------------
def test_drift_reports_missing_and_orphan(db, owner_id):
    log_id = raw_log("桥接-绕过接口直写")  # 有 log 没 task
    assert log_bridge.drift() == {"missing": [log_id], "orphan": [], "tombstoned": []}

    fixed = log_bridge.resync_links()
    assert fixed["created"] == 1
    assert log_bridge.drift() == {"missing": [], "orphan": [], "tombstoned": []}

    # 手工造一条 legacy task 但旧记录不存在 → 孤儿
    with UnitOfWork() as uow:
        uow.tasks.create(owner_id, {"title": "桥接-孤儿", "client_uuid": "legacy:999001"})
    assert log_bridge.drift()["orphan"] == [999001]

    cleaned = log_bridge.resync_links()
    assert cleaned["deleted"] == 1
    assert snapshot(999001, owner_id)["deleted_at"] is not None, "孤儿只应软删，不应物理消失"
    # 补上墓碑就该算处理完：再报孤儿会让对账永久红灯（见下一个用例）
    assert log_bridge.drift()["orphan"] == []
    assert log_bridge.drift()["tombstoned"] == [999001]


def test_bridged_delete_leaves_no_phantom_drift(db, owner_id):
    """正常删过一条旧记录，不能从此再也绿不了（2026-12-01 生产库上实际触发）。

    桥接的删除语义是「软删留墓碑」，所以「log 没了 + task 已是墓碑」是**正确终态**。
    旧实现把它算进 orphan：用户只要删过一条记录，`quality_gate.py` 就永久 exit=2，
    而且 `resync_links()` 每次启动都要为每条历史墓碑重跑一遍事务。
    真正的坏案（绕过接口直接 `DELETE FROM log_entries`）不留墓碑，task 仍然可见，
    依旧会被 orphan 抓到——所以 `test_drift_reports_missing_and_orphan` 的检出率没降。
    """
    log_id = repo.add_log("桥接-删完要对得上", "doing")
    repo.delete_log(log_id)

    assert log_bridge.drift() == {"missing": [], "orphan": [], "tombstoned": [log_id]}, (
        "已墓碑的条目不该再算漂移"
    )

    again = log_bridge.resync_links()
    assert again["deleted"] == 0, "已打墓碑的条目被当成孤儿反复处理"
    assert again["scanned"] == 0, "启动自愈不该把历史墓碑算进待扫面"


def test_reconcile_repairs_content_drift(db, owner_id):
    """绕过接口直接改库：结构没缺（drift 报不了），只有内容级比对 --reconcile 能修。"""
    log_id = repo.add_log("桥接-内容漂移", "doing")
    conn = repo.get_connection()
    conn.execute("UPDATE log_entries SET title = ?, type = ? WHERE id = ?", ("改过标题", "done", log_id))
    conn.commit()
    conn.close()

    assert log_bridge.drift() == {"missing": [], "orphan": [], "tombstoned": []}, "结构没缺，drift 不该报警"
    assert log_bridge.reconcile()["updated"] == 1
    snap = snapshot(log_id, owner_id)
    assert snap["title"] == "改过标题" and snap["status"] == "done"


@pytest.mark.parametrize(
    ("log_type", "want"),
    [("todo", "todo"), ("doing", "doing"), ("done", "done"), ("blocked", "blocked"), ("note", "note")],
)
def test_status_map_matches_migration(db, owner_id, log_type, want):
    """与 0002_data_bridge 的映射必须逐一对齐：改一边不改另一边就会出现两套事实。"""
    assert log_bridge.STATUS_MAP[log_type] == want
    assert snapshot(repo.add_log(f"桥接-状态-{log_type}", log_type), owner_id)["status"] == want
