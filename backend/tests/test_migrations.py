"""迁移链可反复执行（M0 红线用例 5 的自动化版）。

之前这条只在 `docs/20-PLANNING/MILESTONES.md` 里打着 ✅，靠的是**带旧表的生产库**手跑；
空库上 `downgrade base` 其实一直报 `no such table: log_entries`（0002 的 downgrade 尾部
无条件子查询旧表），2026-12-01 才被发现。所以这里必须自动跑，而不是再写一句「已验证」。

用 alembic 的编程接口而不是 subprocess：命令与断言在同一个进程里，
`DATABASE_PATH` 由 `db_file` fixture 指到临时文件，不会碰到 `backend/data/worklog_data.db`。
"""
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[1]
HEAD = "head"
BEFORE_0003 = "0002_data_bridge"
INDEX = "uq_project_owner_name_active"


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
