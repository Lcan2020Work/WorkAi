"""M5-E change_log 压缩回归：保留规则 / min_cursor 水位 / 游标单调。

保留规则三条取并集（compaction.py docstring）：
  1. 窗口内全部行；
  2. 每实体最新一条；
  3. 全部 delete 墓碑。
外加水位的硬约束：被删最大 id 持久化到 app_settings['sync.min_cursor'] 并由
/sync/state 与 /sync/changes 暴露；删除不重置自增序列（新行 id 恒大于历史最大游标）。
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from app.db.engine import session_scope
from app.db.models import AppSetting, ChangeLog
from app.shared.sync.changelog_repo import ChangeLogRepository
from app.shared.sync.compaction import MIN_CURSOR_KEY, compact_change_log, read_min_cursor

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import compact_changelog  # noqa: E402

NOW = datetime(2026, 12, 31, 12, 0, 0)
OLD = NOW - timedelta(days=90)
RECENT = NOW - timedelta(days=1)


def _seed(session, specs):
    """按 (entity_type, entity_id, op, ts) 造行，返回与输入同序的自增 id 列表。"""
    ids = []
    for entity_type, entity_id, op, ts in specs:
        row = ChangeLog(entity_type=entity_type, entity_id=str(entity_id), op=op, ts=ts)
        session.add(row)
        session.flush()
        ids.append(int(row.id))
    return ids


# ---------------- 保留规则 ----------------


def test_compaction_keeps_window_latest_and_tombstones(db):
    with session_scope() as s:
        ids = _seed(
            s,
            [
                ("task", 1, "create", OLD),  # 0：旧且非最新 → 删
                ("task", 1, "update", OLD),  # 1：每实体最新 → 留
                ("task", 2, "create", OLD),  # 2：旧但唯一（即最新）→ 留
                ("task", 3, "create", OLD),  # 3：旧且非最新 → 删
                ("task", 3, "update", OLD),  # 4：最新 → 留
                ("task", 4, "delete", OLD),  # 5：旧 delete 墓碑 → 留（设备据此删本地副本）
                ("task", 5, "create", RECENT),  # 6：窗口内 → 留
                ("task", 6, "update", OLD),  # 7：旧且非最新 → 删
                ("task", 6, "update", OLD + timedelta(seconds=1)),  # 8：最新 → 留
            ],
        )
    with session_scope() as s:
        stats = compact_change_log(s, retention_days=30, now=NOW)

    assert stats["total_before"] == 9
    assert stats["deleted"] == 3
    assert stats["kept"] == 6
    assert stats["max_deleted_id"] == ids[7]
    assert stats["min_cursor"] == ids[7]

    with session_scope() as s:
        kept = {row[0] for row in s.execute(select(ChangeLog.id)).all()}
        assert kept == {ids[1], ids[2], ids[4], ids[5], ids[6], ids[8]}
        assert read_min_cursor(s) == ids[7]
        setting = s.get(AppSetting, MIN_CURSOR_KEY)
        assert setting is not None and int(setting.value) == ids[7], "水位必须持久化到 app_settings"


def test_dry_run_counts_without_deleting_or_moving_min_cursor(db):
    with session_scope() as s:
        _seed(s, [("task", 1, "create", OLD), ("task", 1, "update", OLD)])
    with session_scope() as s:
        stats = compact_change_log(s, retention_days=30, now=NOW, dry_run=True)
    assert stats["dry_run"] is True
    assert stats["deleted"] == 1
    assert stats["min_cursor"] == 0, "dry_run 不得推进水位"
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(ChangeLog)).scalar() == 2
        assert read_min_cursor(s) == 0


def test_second_run_is_noop_and_new_rows_keep_cursor_monotonic(db):
    with session_scope() as s:
        ids = _seed(s, [("task", 1, "create", OLD), ("task", 1, "update", OLD)])
    with session_scope() as s:
        first = compact_change_log(s, retention_days=30, now=NOW)
    assert first["deleted"] == 1 and first["min_cursor"] == ids[0]

    with session_scope() as s:
        second = compact_change_log(s, retention_days=30, now=NOW)
    assert second["deleted"] == 0
    assert second["min_cursor"] == ids[0], "无删除时水位不得回退"

    with session_scope() as s:
        new_id = ChangeLogRepository(s).record("task", 1, "update", patch={"title": "压缩后新写"})
    assert new_id > ids[1] > first["min_cursor"], "删除重置了自增序列 → 新游标落回水位内会被设备漏掉"


def test_invalid_retention_days_rejected(db):
    with session_scope() as s:
        with pytest.raises(ValueError):
            compact_change_log(s, retention_days=0)
        with pytest.raises(ValueError):
            compact_change_log(s, retention_days=-5)


def test_read_min_cursor_falls_back_to_zero_on_garbage(db):
    with session_scope() as s:
        s.add(AppSetting(key=MIN_CURSOR_KEY, value="not-a-number"))
    with session_scope() as s:
        assert read_min_cursor(s) == 0, "异常水位按 0 兜底（宁可走全量基线）"


# ---------------- 接口协同：/sync/state 与 /sync/changes 暴露 min_cursor ----------------


def test_sync_api_exposes_min_cursor_after_compaction(client):
    created = client.post("/api/v1/tasks", json={"title": "压缩-任务"}).json()["data"]
    tid = created["id"]
    patched = client.patch(f"/api/v1/tasks/{tid}", json={"title": "压缩-任务-改"})
    assert patched.status_code == 200

    with session_scope() as s:
        s.execute(update(ChangeLog).values(ts=datetime(2020, 1, 1)))
    with session_scope() as s:
        stats = compact_change_log(s, retention_days=30)
    assert stats["deleted"] >= 1
    min_cursor = stats["min_cursor"]
    assert min_cursor == stats["max_deleted_id"] > 0

    state = client.get("/api/v1/sync/state").json()["data"]
    assert state["min_cursor"] == min_cursor
    changes = client.get("/api/v1/sync/changes", params={"since": 0}).json()["data"]
    assert changes["min_cursor"] == min_cursor
    cursors = [c["cursor"] for c in changes["changes"]]
    assert cursors and all(c > min_cursor for c in cursors), "保留段必须全部在新水位之后"
    assert any(c["entity_id"] == str(tid) and c["op"] == "update" for c in changes["changes"])

    # 压缩后新写：游标仍在保留段之后、可被增量拉到
    client.post("/api/v1/tasks", json={"title": "压缩后新任务"})
    pulled = client.get("/api/v1/sync/changes", params={"since": state["server_cursor"]}).json()["data"]
    assert pulled["min_cursor"] == min_cursor
    assert any(c["op"] == "create" for c in pulled["changes"])


# ---------------- CLI（scripts/compact_changelog.py）----------------


def test_cli_dry_run_then_apply(db, capsys):
    with session_scope() as s:
        ids = _seed(s, [("task", 1, "create", OLD), ("task", 1, "update", OLD)])

    assert compact_changelog.main(["--days", "30", "--dry-run"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["deleted"] == 1 and dry["min_cursor"] == 0
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(ChangeLog)).scalar() == 2

    assert compact_changelog.main(["--days", "30"]) == 0
    real = json.loads(capsys.readouterr().out)
    assert real["deleted"] == 1 and real["min_cursor"] == ids[0]
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(ChangeLog)).scalar() == 1

    assert compact_changelog.main(["--days", "0"]) == 2
    assert "FAIL" in capsys.readouterr().err
