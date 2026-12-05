"""TD-29：计时器时间戳一律 UTC，且桥接真正同步 started/ended。

修前两个缺陷：
1. `_now_str()` 写本地时间字符串，0002 当 naive UTC 搬运后快 8 小时（UTC+8）；
2. 桥接 `desired_fields` 带着 started/ended，但 task_repo 白名单没有这两个字段，
   被静默丢弃——tasks 永远拿不到计时时间，_diff 还每次判「幻影漂移」。
"""

import sqlite3
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import repository as repo
from app.db.models import ChangeLog
from app.db.uow import UnitOfWork
from app.services import log_bridge

FMT = "%Y-%m-%d %H:%M:%S"


def _log_row(db, log_id: int) -> dict:
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM log_entries WHERE id = ?", (log_id,)).fetchone())


def _timer_snapshot(log_id: int, owner_id: int) -> dict:
    """会话内取纯值（同 test_log_bridge 的助手口径，避免惰性加载出会话）。"""
    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(log_bridge.legacy_key(log_id), owner_id)
        assert task is not None, "计时记录没有桥接成 task"
        return {
            "id": task.id,
            "started_at": task.started_at,
            "ended_at": task.ended_at,
            "version": task.version,
        }


def test_start_timer_writes_utc(db, owner_id):
    log_id = repo.add_log("计时-开始", "doing")
    before = datetime.now(timezone.utc).replace(microsecond=0)
    assert repo.start_timer(log_id)
    after = datetime.now(timezone.utc)
    started = datetime.strptime(_log_row(db, log_id)["start_time"], FMT).replace(tzinfo=timezone.utc)
    assert before <= started <= after, "start_time 不在当前 UTC 窗口内（写成了本地时间）"


def test_stop_timer_duration_uses_utc_on_both_ends(db, owner_id):
    """时长 = UTC now - UTC start：只改 _now_str 不改减法，这里会错 8 小时。"""
    log_id = repo.add_log("计时-停止", "doing")
    repo.start_timer(log_id)
    # 把 start_time 拨回 30 分钟前（UTC 串）：不 sleep，也验证时长与时区无关
    started = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime(FMT)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE log_entries SET start_time = ? WHERE id = ?", (started, log_id))
        conn.commit()

    before = datetime.now(timezone.utc).replace(microsecond=0)
    assert repo.stop_timer(log_id) is not None
    after = datetime.now(timezone.utc)

    row = _log_row(db, log_id)
    assert row["duration_min"] == 30, f"时长不对：{row['duration_min']}（两端时区不一致会差 480 分钟）"
    assert row["start_time"] is None
    ended = datetime.strptime(row["end_time"], FMT).replace(tzinfo=timezone.utc)
    assert before <= ended <= after, "end_time 不在当前 UTC 窗口内"


def test_timer_fields_reach_tasks_and_change_log(db, owner_id):
    log_id = repo.add_log("计时-过桥", "doing")
    repo.start_timer(log_id)
    snap = _timer_snapshot(log_id, owner_id)
    assert snap["started_at"] is not None, "桥接把 started_at 丢了（CREATABLE 白名单回归）"
    started = snap["started_at"]

    repo.stop_timer(log_id)
    snap = _timer_snapshot(log_id, owner_id)
    assert snap["ended_at"] is not None, "桥接把 ended_at 丢了（PATCHABLE 白名单回归）"
    assert snap["started_at"] == started

    with UnitOfWork() as uow:
        patches = [
            row[0]
            for row in uow.session.execute(
                select(ChangeLog.patch).where(
                    ChangeLog.entity_type == "task", ChangeLog.entity_id == str(snap["id"])
                )
            ).all()
        ]
    assert any("started_at" in p for p in patches), "计时变更没进变更流（ADR-004）"
    assert any("ended_at" in p for p in patches)


def test_repeat_sync_after_timer_has_no_phantom_drift(db, owner_id):
    """修前：白名单丢弃 started/ended → _diff 永远判「变了」，每次计时白跑 update。"""
    log_id = repo.add_log("计时-幻影漂移", "doing")
    repo.start_timer(log_id)
    version = _timer_snapshot(log_id, owner_id)["version"]
    assert log_bridge.sync_log(log_id) == "unchanged"
    assert _timer_snapshot(log_id, owner_id)["version"] == version


def test_touch_rule_run_writes_utc(db, owner_id):
    rule_id = repo.add_rule("规则-UTC", "log_created", {}, [])
    before = datetime.now(timezone.utc).replace(microsecond=0)
    repo.touch_rule_run(rule_id)
    after = datetime.now(timezone.utc)
    rules = {r["id"]: r for r in repo.list_rules()}
    ran = datetime.strptime(rules[rule_id]["last_run_at"], FMT).replace(tzinfo=timezone.utc)
    assert before <= ran <= after, "last_run_at 写成了本地时间（前端已改按 UTC 解析显示）"
