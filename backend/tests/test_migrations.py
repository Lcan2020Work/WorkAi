"""迁移链可反复执行（M0 红线用例 5 的自动化版）。

之前这条只在 `docs/20-PLANNING/MILESTONES.md` 里打着 ✅，靠的是**带旧表的生产库**手跑；
空库上 `downgrade base` 其实一直报 `no such table: log_entries`（0002 的 downgrade 尾部
无条件子查询旧表），2026-12-01 才被发现。所以这里必须自动跑，而不是再写一句「已验证」。

用 alembic 的编程接口而不是 subprocess：命令与断言在同一个进程里，
`DATABASE_PATH` 由 `db_file` fixture 指到临时文件，不会碰到 `backend/data/worklog_data.db`。
"""
import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[1]
HEAD = "head"
BEFORE_0003 = "0002_data_bridge"
INDEX = "uq_project_owner_name_active"
BEFORE_0004 = "0003_project_name_unique"
AUDIT = "_migration_0004_backfill"
MARKER = "migration-0004"


@pytest.fixture
def alembic_cfg(db_file, monkeypatch):
    cfg = Config(str(BACKEND / "alembic.ini"))
    # script_location 在 ini 里是相对 cwd 的，测试进程的 cwd 不保证是 backend → 转绝对路径
    cfg.set_main_option("script_location", str(BACKEND / "app" / "db" / "migrations"))
    # 0001 的 downgrade 是 drop_all，默认被闸门拦住了（2026-12-01 事故后加的）；
    # 本用例就是在临时库上验证整条链可反复跑，所以显式放行。
    monkeypatch.setenv("ALLOW_DROP_ALL", "1")
    return cfg


def _tables(path):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _indexes(path, table):
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute(f"PRAGMA index_list('{table}')")}


def test_clean_db_chain_is_repeatable(alembic_cfg, db_file):
    """升 → 降 → 升 → 降 → 升：每一轮都必须得到同一套结构。"""
    for _ in range(2):
        command.upgrade(alembic_cfg, HEAD)
        tables = _tables(db_file)
        assert {"tasks", "projects", "change_log", "sync_conflicts"} <= tables
        assert INDEX in _indexes(db_file, "projects"), (
            "唯一索引没跟上：0001 走 create_all 会带，走 0003 要补，两条路都得有"
        )
        command.downgrade(alembic_cfg, "base")
        # 不留半成品：0001 的 downgrade 是 drop_all，而 groups↔users 存在 FK 环，
        # SQLAlchemy 会报 “Can't sort tables for DROP” 并按不确定顺序删。
        # 真留了表就必须显式排序，不能继续当成“能回滚”。
        left = _tables(db_file) - {"alembic_version"}
        assert not left, f"downgrade base 没清干净，残留：{sorted(left)}"


def test_0003_merges_duplicates_before_adding_the_index(alembic_cfg, db_file):
    """脏库升上来：先合并重复，再建索引；顺序反了会直接 IntegrityError 建不上。

    这里复刻生产当时的样子——索引不存在 + 同名两行 + 一条任务挂在后面那行上。
    """
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        conn.execute(f"DROP INDEX IF EXISTS {INDEX}")
        # 回到 0002，让 0003 从「脏库」这一侧重新跑一遍
        conn.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_0003,))
        keeper = conn.execute(
            "INSERT INTO projects (name, status, owner_id, created_at, updated_at, version)"
            " VALUES ('撞名项目', 'active', 1, '2026-12-01 08:51:18', '2026-12-01 08:51:18', 1)"
        ).lastrowid
        loser = conn.execute(
            "INSERT INTO projects (name, status, owner_id, created_at, updated_at, version)"
            " VALUES ('撞名项目', 'active', 1, '2026-12-01 08:51:18', '2026-12-01 08:51:18', 1)"
        ).lastrowid
        conn.execute(
            "INSERT INTO tasks (title, status, priority, work_date, project_id, owner_id,"
            " created_at, updated_at, version) VALUES ('挂在重复项目上的任务', 'todo', 'normal',"
            " '2026-12-01', ?, 1, '2026-12-01 08:51:18', '2026-12-01 08:51:18', 1)",
            (loser,),
        )
        task_id = conn.execute("SELECT id FROM tasks WHERE project_id = ?", (loser,)).fetchone()[0]
        # 墓碑同名行：它不在部分索引里，也不该被当成重复扫掉
        ghost = conn.execute(
            "INSERT INTO projects (name, status, owner_id, created_at, updated_at, version, deleted_at)"
            " VALUES ('撞名项目', 'archived', 1, '2026-12-01 08:00:00', '2026-12-01 08:00:00', 1,"
            " '2026-12-01 08:30:00')"
        ).lastrowid
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        active = [r[0] for r in conn.execute(
            "SELECT id FROM projects WHERE name = '撞名项目' AND deleted_at IS NULL ORDER BY id")]
        # 任务必须跟着活下来的那行：ON DELETE SET NULL 会把归属静默抹掉
        row = conn.execute("SELECT project_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        ghost_alive = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE id = ?", (ghost,)
        ).fetchone()[0]

    assert active == [keeper], f"重复行没合并干净：{active}（期望只剩最小 id {keeper}）"
    assert row[0] == keeper, f"任务被 SET NULL 甩成无项目了：project_id={row[0]}"
    assert ghost_alive == 1, "已软删的同名行被误删了（部分索引只约束活跃行）"
    assert INDEX in _indexes(db_file, "projects")


def _add_task(conn, title, status, updated_at, completed_at=None, version=1):
    """直插一行任务（raw SQL，不走 ORM）：复刻 0002 搬完后的库内状态。"""
    return conn.execute(
        "INSERT INTO tasks (title, status, priority, work_date, owner_id,"
        " created_at, updated_at, version, completed_at)"
        " VALUES (?, ?, 'normal', '2026-11-27', 1, ?, ?, ?, ?)",
        (title, status, updated_at, updated_at, version, completed_at),
    ).lastrowid


def test_0004_backfills_done_null_completed_at(alembic_cfg, db_file):
    """done+NULL 回填为 updated_at；已有值的行与 todo 行一根手指都不能碰。

    同时验证 ADR-004：回填必须补记 change_log（否则增量同步端漏变更）。"""
    command.upgrade(alembic_cfg, BEFORE_0004)
    with sqlite3.connect(db_file) as conn:
        dirty = _add_task(conn, "旧模板标完成", "done", "2026-11-27 03:00:00")
        intact = _add_task(conn, "桥接带完成时间", "done", "2026-11-27 04:00:00",
                           completed_at="2026-11-27 05:00:00")
        todo = _add_task(conn, "未完成", "todo", "2026-11-27 06:00:00")
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        filled = conn.execute(
            "SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        kept = conn.execute(
            "SELECT completed_at, version FROM tasks WHERE id = ?", (intact,)).fetchone()
        untouched = conn.execute(
            "SELECT completed_at FROM tasks WHERE id = ?", (todo,)).fetchone()
        rows = conn.execute(
            "SELECT op, patch, version_after FROM change_log WHERE device_id = ?",
            (MARKER,)).fetchall()

    assert filled == ("2026-11-27 03:00:00", 2), f"回填值/版本不对：{filled}"
    assert kept == ("2026-11-27 05:00:00", 1), f"已有完成时间的行被动了：{kept}"
    assert untouched[0] is None, "todo 行被误回填"
    assert len(rows) == 1, f"变更流应恰好 1 条，实得 {len(rows)}"
    op_, patch, version_after = rows[0]
    assert op_ == "update"
    assert json.loads(patch) == {"completed_at": "2026-11-27T03:00:00"}
    assert version_after == 2


def test_0004_rerun_is_idempotent(alembic_cfg, db_file):
    """版本号拨回 0003 再升（0003 用例的同款手法）：值/版本/变更流都不变。"""
    command.upgrade(alembic_cfg, BEFORE_0004)
    with sqlite3.connect(db_file) as conn:
        dirty = _add_task(conn, "旧模板标完成", "done", "2026-11-27 03:00:00")
        conn.commit()
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_0004,))
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        row = conn.execute(
            "SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        n = conn.execute(
            "SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
    assert row == ("2026-11-27 03:00:00", 2), f"重跑把值或版本又动了一遍：{row}"
    assert n == 1, f"重跑重复记账：{n} 条"


def test_0004_downgrade_only_reverts_untouched_rows(alembic_cfg, db_file):
    """回滚只还原「后来没再动过」的行；用户重新完成的时间不能被抹掉。"""
    command.upgrade(alembic_cfg, BEFORE_0004)
    with sqlite3.connect(db_file) as conn:
        dirty = _add_task(conn, "回填后没动过", "done", "2026-11-27 03:00:00")
        again = _add_task(conn, "回填后重新完成", "done", "2026-11-27 04:00:00")
        conn.commit()
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        # 模拟用户后来又重新完成了一次（completed_at 已不等于回填快照）
        conn.execute("UPDATE tasks SET completed_at = '2026-12-02 01:00:00' WHERE id = ?",
                     (again,))
        conn.commit()

    command.downgrade(alembic_cfg, BEFORE_0004)

    with sqlite3.connect(db_file) as conn:
        reverted = conn.execute(
            "SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        preserved = conn.execute(
            "SELECT completed_at FROM tasks WHERE id = ?", (again,)).fetchone()
        n = conn.execute(
            "SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
    assert reverted == (None, 1), f"未动过的行没还原：{reverted}"
    assert preserved[0] == "2026-12-02 01:00:00", "用户重新完成的时间被回滚抹掉了"
    assert n == 0, "回填记的变更流没删干净"
    assert AUDIT not in _tables(db_file), "审计表残留（会撞「不留残表」红线）"


def test_0004_on_empty_db_is_noop(alembic_cfg, db_file):
    """空库（全新部署走 0001 create_all）升上来：不记账、审计表空。"""
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        audited = conn.execute(f"SELECT COUNT(*) FROM {AUDIT}").fetchone()[0]
        n = conn.execute(
            "SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
    assert audited == 0
    assert n == 0
