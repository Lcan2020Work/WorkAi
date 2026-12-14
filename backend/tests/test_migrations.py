"""迁移链可反复执行（M0 红线用例 5 的自动化版）。

之前这条只在 `docs/20-PLANNING/MILESTONES.md` 里打着 ✅，靠的是**带旧表的生产库**手跑；
空库上 `downgrade base` 其实一直报 `no such table: log_entries`（0002 的 downgrade 尾部
无条件子查询旧表），2026-12-01 才被发现。所以这里必须自动跑，而不是再写一句「已验证」。

用 alembic 的编程接口而不是 subprocess：命令与断言在同一个进程里，
`DATABASE_PATH` 由 `db_file` fixture 指到临时文件，不会碰到 `backend/data/worklog_data.db`。
"""

import importlib.util
import io
import json
import re
import sqlite3
import warnings
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, create_engine, create_mock_engine, text

from app.db.models import Base

BACKEND = Path(__file__).resolve().parents[1]
HEAD = "head"
BEFORE_0003 = "0002_data_bridge"
INDEX = "uq_project_owner_name_active"
BEFORE_0004 = "0003_project_name_unique"
AUDIT = "_migration_0004_backfill"
MARKER = "migration-0004"
BEFORE_0005 = "0004_backfill_completed_at"
AUDIT5_LOG = "_migration_0005_log_timer"
AUDIT5_TASK = "_migration_0005_task_timer"
AUDIT5_RULE = "_migration_0005_rule_timer"
MARKER5 = "migration-0005"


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
        assert {"tasks", "projects", "change_log", "sync_conflicts", "refresh_tokens"} <= tables
        assert INDEX in _indexes(db_file, "projects"), (
            "唯一索引没跟上：0001 走 create_all 会带，走 0003 要补，两条路都得有"
        )
        command.downgrade(alembic_cfg, "base")
        # 不留半成品：0001 的 downgrade 是 drop_all。groups↔users 的 FK 环已在 TD-22
        # 用 use_alter + 命名约束打穿（“Can't sort tables for DROP” 警告随之消失，
        # 文件尾部两条 TD-22 用例直接锁住双方言行为）。真留了表就必须显式排序，
        # 不能继续当成“能回滚”。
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
        active = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM projects WHERE name = '撞名项目' AND deleted_at IS NULL ORDER BY id"
            )
        ]
        # 任务必须跟着活下来的那行：ON DELETE SET NULL 会把归属静默抹掉
        row = conn.execute("SELECT project_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        ghost_alive = conn.execute("SELECT COUNT(*) FROM projects WHERE id = ?", (ghost,)).fetchone()[0]
        unique_bit = next(
            (r[2] for r in conn.execute("PRAGMA index_list('projects')") if r[1] == INDEX), None
        )
        index_cols = [r[2] for r in conn.execute(f"PRAGMA index_info('{INDEX}')")]
        ddl_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)
        ).fetchone()
        index_ddl = ddl_row[0] if ddl_row else ""

    assert active == [keeper], f"重复行没合并干净：{active}（期望只剩最小 id {keeper}）"
    assert row[0] == keeper, f"任务被 SET NULL 甩成无项目了：project_id={row[0]}"
    assert ghost_alive == 1, "已软删的同名行被误删了（部分索引只约束活跃行）"
    assert INDEX in _indexes(db_file, "projects")
    # 0003 自身 create_index 的参数同样要锁：test_0003_index_name_matches_model
    # 校验的是模型侧语义，迁移侧删 unique / 调列序此前全盲（c6bb1e9 评审 S-1：
    # 实测删掉 unique=True 后全量仍绿）。这条路径走的正是旧库——索引由 0003
    # 亲手补建。谓词方向：删/弱化已由墓碑行在 upgrade 阶段撞 IntegrityError
    # 兜住；endswith 精确收尾守的是「增强」——追加条件后 DDL 仍以原谓词开头，
    # 子串匹配会假绿；收尾锚定与名字用例的精确比对同口径（名字用例比对源自
    # c6bb1e9 评审 S-2；本处收尾锚定源自 5c6d06b 评审建议 1）。
    assert unique_bit == 1 and index_cols == ["owner_id", "name"], (
        f"0003 建出的索引语义漂移：unique={unique_bit}，列={index_cols}"
    )
    assert index_ddl.endswith("WHERE deleted_at IS NULL"), f"0003 建出的部分索引谓词漂移：{index_ddl}"


def test_0003_index_name_matches_model():
    """0003 的 INDEX_NAME 必须与模型声明的唯一索引同名且语义一致（cb3b6a3 评审 O-2）。

    离线断言看不见常量漂移（0003 离线不渲染任何 DDL）；若常量与模型不一致，
    在线升级会按错误的名字建/查索引，而测试矩阵全盲（结构反向断言只管库里
    对象名，不管迁移常量）。versions/ 不是 Python 包（无 __init__.py），
    按文件路径加载迁移模块取常量。光比名字不够：常量若恰好落到同表的其他
    真实索引名上，名字断言仍绿，故再锁 unique / 列序 / sqlite 部分谓词三要素。
    谓词锁到原文 deleted_at IS NULL 而非只看「是部分索引」：后者在模型谓词
    漂移（如追加 status 条件）时仍绿，0001 create_all 与 0003 旧库补建会分叉。
    """
    path = BACKEND / "app" / "db" / "migrations" / "versions" / "0003_project_name_unique.py"
    spec = importlib.util.spec_from_file_location("migration_0003_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    model_indexes = {ix.name: ix for ix in Base.metadata.tables["projects"].indexes}
    index = model_indexes.get(module.INDEX_NAME)
    assert index is not None, (
        f"0003.INDEX_NAME={module.INDEX_NAME!r} 不在模型的 projects 索引集合 {sorted(model_indexes)} 中"
    )
    assert index.unique and [c.name for c in index.columns] == ["owner_id", "name"], (
        f"{module.INDEX_NAME} 不是 (owner_id, name) 唯一索引：unique={index.unique}"
    )
    where = index.dialect_options["sqlite"].get("where")
    assert where is not None and str(where) == "deleted_at IS NULL", (
        f"{module.INDEX_NAME} 的 sqlite 部分谓词漂移：{where}"
    )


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
        intact = _add_task(
            conn, "桥接带完成时间", "done", "2026-11-27 04:00:00", completed_at="2026-11-27 05:00:00"
        )
        todo = _add_task(conn, "未完成", "todo", "2026-11-27 06:00:00")
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        filled = conn.execute("SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        kept = conn.execute("SELECT completed_at, version FROM tasks WHERE id = ?", (intact,)).fetchone()
        untouched = conn.execute("SELECT completed_at FROM tasks WHERE id = ?", (todo,)).fetchone()
        rows = conn.execute(
            "SELECT op, patch, version_after FROM change_log WHERE device_id = ?", (MARKER,)
        ).fetchall()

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
        row = conn.execute("SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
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
        conn.execute("UPDATE tasks SET completed_at = '2026-12-02 01:00:00' WHERE id = ?", (again,))
        conn.commit()

    command.downgrade(alembic_cfg, BEFORE_0004)

    with sqlite3.connect(db_file) as conn:
        reverted = conn.execute("SELECT completed_at, version FROM tasks WHERE id = ?", (dirty,)).fetchone()
        preserved = conn.execute("SELECT completed_at FROM tasks WHERE id = ?", (again,)).fetchone()
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
    assert reverted == (None, 1), f"未动过的行没还原：{reverted}"
    assert preserved[0] == "2026-12-02 01:00:00", "用户重新完成的时间被回滚抹掉了"
    assert n == 0, "回填记的变更流没删干净"
    assert AUDIT not in _tables(db_file), "审计表残留（会撞「不留残表」红线）"


def test_0004_on_empty_db_is_noop(alembic_cfg, db_file):
    """空库（全新部署走 0001 create_all）升上来：不记账、审计表空。"""
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        audited = conn.execute(f"SELECT COUNT(*) FROM {AUDIT}").fetchone()[0]
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER,)).fetchone()[0]
    assert audited == 0
    assert n == 0


# ---------------- 0005：TD-29 本地时间串清洗成 UTC ----------------


def _add_legacy_task(conn, log_id, status, started=None, ended=None, completed=None, version=1):
    """直插一行 legacy task：复刻 0002 把本地串当 naive UTC 搬完后的库内状态。"""
    return conn.execute(
        "INSERT INTO tasks (title, status, priority, work_date, owner_id,"
        " created_at, updated_at, version, client_uuid, started_at, ended_at, completed_at)"
        " VALUES (?, ?, 'normal', '2026-11-27', 1, '2026-11-27 03:00:00', '2026-11-27 03:00:00', ?, ?, ?, ?, ?)",
        (f"legacy{log_id}", status, version, f"legacy:{log_id}", started, ended, completed),
    ).lastrowid


def _seed_timer_dirty_db(conn):
    """旧表 + 四种 task 形态：全脏 / 只开始 / 0004 回填的 UTC / 混合行。"""
    conn.execute(
        "CREATE TABLE log_entries (id INTEGER PRIMARY KEY, date TEXT, title TEXT, type TEXT,"
        " start_time TEXT, end_time TEXT, duration_min INTEGER DEFAULT 0, created_at TEXT)"
    )
    conn.execute(
        "INSERT INTO log_entries (id, date, title, type, start_time, end_time) VALUES"
        " (1, '2026-11-27', '计时完成', 'done', '2026-11-27 18:00:00', '2026-11-27 19:30:00'),"
        " (2, '2026-11-27', '只开始', 'doing', '2026-11-27 20:00:00', NULL)"
    )
    conn.execute("CREATE TABLE workflow_rules (id INTEGER PRIMARY KEY, name TEXT, last_run_at TEXT)")
    conn.execute("INSERT INTO workflow_rules VALUES (1, '规则', '2026-11-27 19:30:05')")
    t1 = _add_legacy_task(
        conn, 1, "done", "2026-11-27 18:00:00", "2026-11-27 19:30:00", "2026-11-27 19:30:00"
    )
    t2 = _add_legacy_task(conn, 2, "doing", "2026-11-27 20:00:00")
    # 0004 回填的行（completed=updated_at，带微秒）：无 log 对应，一根手指都不能碰
    t3 = _add_legacy_task(conn, 9, "done", completed="2026-12-01 10:04:55.302464")
    # 混合行：started 是本地串，completed 是 0004 回填的 UTC → 只转 started
    t5 = _add_legacy_task(conn, 5, "doing", "2026-11-27 21:00:00", completed="2026-12-01 10:04:55.302464")
    conn.commit()
    return t1, t2, t3, t5


def test_0005_converts_local_strings_to_utc(alembic_cfg, db_file):
    """本地串 -8h；0004 回填的 completed 不碰；补记账只含实际被转的字段。"""
    command.upgrade(alembic_cfg, BEFORE_0005)
    with sqlite3.connect(db_file) as conn:
        t1, t2, t3, t5 = _seed_timer_dirty_db(conn)

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        logs = conn.execute("SELECT id, start_time, end_time FROM log_entries ORDER BY id").fetchall()
        rule = conn.execute("SELECT last_run_at FROM workflow_rules WHERE id = 1").fetchone()[0]
        rows = {
            r[0]: r[1:]
            for r in conn.execute("SELECT id, started_at, ended_at, completed_at, version FROM tasks")
        }
        marks = conn.execute(
            "SELECT entity_id, patch, version_after FROM change_log WHERE device_id = ?", (MARKER5,)
        ).fetchall()

    assert logs == [(1, "2026-11-27 10:00:00", "2026-11-27 11:30:00"), (2, "2026-11-27 12:00:00", None)], (
        f"旧表清洗不对：{logs}"
    )
    assert rule == "2026-11-27 11:30:05"
    assert rows[t1] == ("2026-11-27 10:00:00", "2026-11-27 11:30:00", "2026-11-27 11:30:00", 2)
    assert rows[t2] == ("2026-11-27 12:00:00", None, None, 2)
    assert rows[t3] == (None, None, "2026-12-01 10:04:55.302464", 1), "0004 回填的行被误转"
    assert rows[t5] == ("2026-11-27 13:00:00", None, "2026-12-01 10:04:55.302464", 2), (
        "混合行的 completed（0004 回填 UTC）被误转"
    )
    assert len(marks) == 3, f"应恰好 3 条记账（t1/t2/t5），实得 {len(marks)}"
    by_id = {int(m[0]): m for m in marks}
    assert json.loads(by_id[t1][1]) == {
        "started_at": "2026-11-27T10:00:00",
        "ended_at": "2026-11-27T11:30:00",
        "completed_at": "2026-11-27T11:30:00",
    }
    assert by_id[t1][2] == 2
    assert json.loads(by_id[t5][1]) == {"started_at": "2026-11-27T13:00:00"}, (
        "patch 混进了未被转换的 completed_at（显式值会误导对端）"
    )


def test_0005_rerun_is_idempotent(alembic_cfg, db_file):
    """版本号拨回 0004 再升：值/版本/记账都不变（审计旧值比对自熄灭）。"""
    command.upgrade(alembic_cfg, BEFORE_0005)
    with sqlite3.connect(db_file) as conn:
        t1, *_ = _seed_timer_dirty_db(conn)
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_0005,))
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        row = conn.execute(
            "SELECT started_at, ended_at, completed_at, version FROM tasks WHERE id = ?", (t1,)
        ).fetchone()
        log = conn.execute("SELECT start_time, end_time FROM log_entries WHERE id = 1").fetchone()
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER5,)).fetchone()[0]
    assert row == ("2026-11-27 10:00:00", "2026-11-27 11:30:00", "2026-11-27 11:30:00", 2), (
        f"重跑把值或版本又动了一遍：{row}"
    )
    assert log == ("2026-11-27 10:00:00", "2026-11-27 11:30:00")
    assert n == 3, f"重跑重复记账：{n} 条"


def test_0005_downgrade_only_reverts_untouched_rows(alembic_cfg, db_file):
    """回滚只还原「清洗后没再动过」的行；后续写入不能被抹掉。"""
    command.upgrade(alembic_cfg, BEFORE_0005)
    with sqlite3.connect(db_file) as conn:
        t1, t2, *_ = _seed_timer_dirty_db(conn)
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        # 模拟清洗后用户/桥接又写了 t1（started 已不等于清洗写入值）
        conn.execute("UPDATE tasks SET started_at = '2026-12-02 05:00:00' WHERE id = ?", (t1,))
        conn.commit()

    command.downgrade(alembic_cfg, BEFORE_0005)

    with sqlite3.connect(db_file) as conn:
        kept = conn.execute("SELECT started_at, version FROM tasks WHERE id = ?", (t1,)).fetchone()
        reverted = conn.execute(
            "SELECT started_at, ended_at, completed_at, version FROM tasks WHERE id = ?", (t2,)
        ).fetchone()
        logs = conn.execute("SELECT id, start_time, end_time FROM log_entries ORDER BY id").fetchall()
        rule = conn.execute("SELECT last_run_at FROM workflow_rules WHERE id = 1").fetchone()[0]
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER5,)).fetchone()[0]
    assert kept == ("2026-12-02 05:00:00", 2), f"后续写入被回滚抹掉了：{kept}"
    assert reverted == ("2026-11-27 20:00:00", None, None, 1), f"未动过的行没还原：{reverted}"
    assert logs == [(1, "2026-11-27 18:00:00", "2026-11-27 19:30:00"), (2, "2026-11-27 20:00:00", None)]
    assert rule == "2026-11-27 19:30:05"
    assert n == 0, "清洗记的变更流没删干净"
    tables = _tables(db_file)
    assert not ({AUDIT5_LOG, AUDIT5_TASK, AUDIT5_RULE} & tables), "审计表残留"


def test_0005_on_empty_db_is_noop(alembic_cfg, db_file):
    """空库（无旧表）升上来：不记账；旧表审计表不建，tasks 审计表空。"""
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        audited = conn.execute(f"SELECT COUNT(*) FROM {AUDIT5_TASK}").fetchone()[0]
        n = conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (MARKER5,)).fetchone()[0]
    assert audited == 0
    assert n == 0
    assert AUDIT5_LOG not in _tables(db_file), "空库不该建旧表审计表"


# ---------------- 0006：refresh_tokens + users 登录安全三列（M4a） ----------------

BEFORE_0006 = "0005_timer_utc_cleansing"
LOGIN_COLUMNS = {"must_change_password", "failed_count", "locked_until"}
TOKEN_COLUMNS = {
    "id",
    "user_id",
    "token_hash",
    "issued_at",
    "expires_at",
    "revoked_at",
    "device_name",
    "created_at",
    "updated_at",
}


def test_0006_adds_refresh_tokens_and_login_columns(alembic_cfg, db_file):
    """旧库补结构：新列带默认值；refresh_tokens 列/索引齐备且 hash 唯一。"""
    command.upgrade(alembic_cfg, BEFORE_0006)
    with sqlite3.connect(db_file) as conn:
        # 0001 是 create_all：升到 0005 时新表与登录三列已被提前建出，不拆回
        # 「真旧库」，0006 的 has_table/has_column 守卫必然跳过，断言命中的就是
        # 模型侧产物（0006 索引名改 _v2 实测本用例仍绿——0004–0013 盲区排查）。
        # 删掉后升级走的是迁移自己的建表/补列 DDL。
        conn.execute("DROP TABLE IF EXISTS refresh_tokens")
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for column in sorted(LOGIN_COLUMNS & user_cols):
            conn.execute(f"ALTER TABLE users DROP COLUMN {column}")
        conn.execute(
            "INSERT INTO users (username, display_name, role, created_at, updated_at)"
            " VALUES ('u1', 'U1', 'member', '2026-12-02 00:00:00', '2026-12-02 00:00:00')"
        )
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        defaults = conn.execute(
            "SELECT must_change_password, failed_count, locked_until FROM users WHERE username = 'u1'"
        ).fetchone()
        token_cols = {r[1] for r in conn.execute("PRAGMA table_info(refresh_tokens)")}
        indexes = _indexes(db_file, "refresh_tokens")
        inserted = conn.execute(
            "INSERT INTO refresh_tokens (user_id, token_hash, issued_at, expires_at)"
            " VALUES (1, 'dup-hash', '2026-12-02 00:00:00', '2026-12-16 00:00:00')"
        ).lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO refresh_tokens (user_id, token_hash, issued_at, expires_at)"
                " VALUES (1, 'dup-hash', '2026-12-02 00:00:00', '2026-12-16 00:00:00')"
            )
        conn.rollback()

    assert LOGIN_COLUMNS <= user_cols
    assert defaults == (0, 0, None), f"新列默认值不对：{defaults}"
    assert TOKEN_COLUMNS <= token_cols
    assert "ix_refresh_tokens_user_id" in indexes
    assert isinstance(inserted, int) and inserted > 0


def test_0006_downgrade_drops_columns_and_table(alembic_cfg, db_file):
    """降级三列与表全部消失（原生 DROP COLUMN，不走 batch 重建）。"""
    command.upgrade(alembic_cfg, HEAD)
    command.downgrade(alembic_cfg, BEFORE_0006)
    with sqlite3.connect(db_file) as conn:
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert not (LOGIN_COLUMNS & user_cols), "users 登录列没删干净"
    assert "refresh_tokens" not in _tables(db_file)


# ══ M2-A：0007 信息域五表 + FTS5 ══════════════════════════════════════
BEFORE_0007 = "0006_login_refresh_tokens"
INFO_TABLES = {"captures", "file_roots", "file_nodes", "materials", "events"}


def _project_columns(path):
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute("PRAGMA table_info(projects)")}


def test_0007_creates_info_tables_and_fts(alembic_cfg, db_file):
    """空库直升 head：五表、projects.client_uuid、FTS5 search_index 全就位且可写可搜。"""
    command.upgrade(alembic_cfg, HEAD)

    assert INFO_TABLES <= _tables(db_file), f"缺表：{sorted(INFO_TABLES - _tables(db_file))}"
    assert "client_uuid" in _project_columns(db_file)
    assert "ix_projects_client_uuid" in _indexes(db_file, "projects")

    with sqlite3.connect(db_file) as conn:
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'search_index'").fetchone()
        assert ddl and "fts5" in ddl[0].lower(), f"search_index 不是 FTS5 虚表：{ddl}"
        conn.execute(
            "INSERT INTO search_index (entity, entity_id, owner_id, title, body)"
            " VALUES ('capture', '1', '1', 'alpha 灵感', '正文')"
        )
        conn.commit()
        hits = conn.execute(
            "SELECT entity_id FROM search_index WHERE search_index MATCH 'alpha'"
        ).fetchall()
    assert hits == [("1",)], "search_index 建了但搜不到：tokenize 配置或 DDL 不对"


def test_0007_upgrades_old_db_without_tables(alembic_cfg, db_file):
    """旧库路径：0006 时代的库没有五表也没有 projects.client_uuid → 0007 必须补出来。

    0001 是 create_all：今天跑空库会把五表提前建出来，掩盖 0007 的建表逻辑。
    这里把结构拆回「旧库」再升，两条路都必须得到同一套结构。
    """
    command.upgrade(alembic_cfg, BEFORE_0007)
    with sqlite3.connect(db_file) as conn:
        # 子表先删（file_nodes/materials 引用 file_roots）
        for table in ("file_nodes", "materials", "file_roots", "events", "captures"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("DROP TABLE IF EXISTS search_index")
        conn.execute("DROP INDEX IF EXISTS ix_projects_client_uuid")
        if "client_uuid" in _project_columns(db_file):
            conn.execute("ALTER TABLE projects DROP COLUMN client_uuid")
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    assert INFO_TABLES <= _tables(db_file), f"旧库升级后缺表：{sorted(INFO_TABLES - _tables(db_file))}"
    assert "client_uuid" in _project_columns(db_file)
    assert "search_index" in _tables(db_file)


def test_0007_downgrade_removes_tables_fts_and_column(alembic_cfg, db_file):
    """降级：五表、search_index、projects.client_uuid 全部消失（FTS5 不在 metadata，必须手删）。"""
    command.upgrade(alembic_cfg, HEAD)
    command.downgrade(alembic_cfg, BEFORE_0007)

    left = INFO_TABLES & _tables(db_file)
    assert not left, f"信息域表没删干净：{sorted(left)}"
    assert "search_index" not in _tables(db_file), "FTS5 虚表不在 metadata，downgrade 必须显式删"
    assert "client_uuid" not in _project_columns(db_file)
    assert "ix_projects_client_uuid" not in _indexes(db_file, "projects")


# ══ M3-A：0008 复盘与知识域七表 ══════════════════════════════════════
BEFORE_0008 = "0007_info_domain"
GROWTH_TABLES = {
    "reviews",
    "documents",
    "document_versions",
    "document_stats",
    "experience",
    "ranking_snapshot",
    "app_settings",
}

_TS = "'2026-12-07 00:00:00'"


def _insert_review(conn, kind="monthly", period_start="2026-12-01"):
    return conn.execute(
        "INSERT INTO reviews (kind, period_start, period_end, owner_id, created_at, updated_at, version)"
        f" VALUES ('{kind}', '{period_start}', '2026-12-31', 1, {_TS}, {_TS}, 1)"
    ).lastrowid


def test_0008_creates_growth_tables(alembic_cfg, db_file):
    """空库直升 head：七表就位，reviews 周期唯一 + documents 分享 token 唯一在 DB 层生效。"""
    command.upgrade(alembic_cfg, HEAD)

    assert GROWTH_TABLES <= _tables(db_file), f"缺表：{sorted(GROWTH_TABLES - _tables(db_file))}"
    assert "uq_review_owner_kind_period" in _indexes(db_file, "reviews")
    assert "uq_document_share_token" in _indexes(db_file, "documents")

    with sqlite3.connect(db_file) as conn:
        _insert_review(conn)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_review(conn)  # 同周期第二篇 → 部分唯一索引拦下（D-23 幂等底座）
        # 软删后可重写同周期（部分索引口径）
        conn.execute("UPDATE reviews SET deleted_at = '2026-12-07 01:00:00'")
        _insert_review(conn)
        # 分享 token：活跃行唯一，软删后可复用
        conn.execute(
            "INSERT INTO documents (title, share_token, owner_id, created_at, updated_at, version)"
            f" VALUES ('文档A', 'tok-abc', 1, {_TS}, {_TS}, 1)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO documents (title, share_token, owner_id, created_at, updated_at, version)"
                f" VALUES ('文档B', 'tok-abc', 1, {_TS}, {_TS}, 1)"
            )
        conn.execute("UPDATE documents SET deleted_at = '2026-12-07 01:00:00' WHERE share_token = 'tok-abc'")
        conn.execute(
            "INSERT INTO documents (title, share_token, owner_id, created_at, updated_at, version)"
            f" VALUES ('文档C', 'tok-abc', 1, {_TS}, {_TS}, 1)"
        )
        conn.commit()


def test_0008_upgrades_old_db_without_tables(alembic_cfg, db_file):
    """旧库路径：0007 时代的库没有七表 → 0008 必须补出来（create_all 提前建表会掩盖本支逻辑）。"""
    command.upgrade(alembic_cfg, BEFORE_0008)
    with sqlite3.connect(db_file) as conn:
        # 子表先删（document_versions/document_stats 引用 documents）
        for table in (
            "document_stats",
            "document_versions",
            "documents",
            "experience",
            "ranking_snapshot",
            "app_settings",
            "reviews",
        ):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    assert GROWTH_TABLES <= _tables(db_file), f"旧库升级后缺表：{sorted(GROWTH_TABLES - _tables(db_file))}"


def test_0008_downgrade_removes_growth_tables(alembic_cfg, db_file):
    """降级：七表全部消失（含 documents 自引用 FK 的子表）。"""
    command.upgrade(alembic_cfg, HEAD)
    command.downgrade(alembic_cfg, BEFORE_0008)

    left = GROWTH_TABLES & _tables(db_file)
    assert not left, f"复盘与知识域表没删干净：{sorted(left)}"


# ══ M4b-A：0009 AI 助手域三表 + reviews.submitted_at ════════════════
BEFORE_0009 = "0008_growth_domain"
ASSISTANT_TABLES = {"conversations", "assistant_messages", "report_comments"}


def _review_columns(path):
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute("PRAGMA table_info(reviews)")}


def test_0009_creates_assistant_tables_and_submitted_at(alembic_cfg, db_file):
    """空库直升 head：三表 + 列就位；tool_call_id 唯一索引在 DB 层生效（CAS 底座）。"""
    command.upgrade(alembic_cfg, HEAD)

    assert ASSISTANT_TABLES <= _tables(db_file), f"缺表：{sorted(ASSISTANT_TABLES - _tables(db_file))}"
    assert "submitted_at" in _review_columns(db_file)
    assert "ix_assistant_messages_tool_call_id" in _indexes(db_file, "assistant_messages")

    with sqlite3.connect(db_file) as conn:
        conv_id = conn.execute(
            "INSERT INTO conversations (title, created_at, updated_at, version)"
            f" VALUES ('新对话', {_TS}, {_TS}, 1)"
        ).lastrowid
        conn.execute(
            "INSERT INTO assistant_messages"
            " (conversation_id, role, content, tool_call_id, created_at, updated_at)"
            f" VALUES ({conv_id}, 'assistant', '提案', 'tc-1', {_TS}, {_TS})"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO assistant_messages"
                " (conversation_id, role, content, tool_call_id, created_at, updated_at)"
                f" VALUES ({conv_id}, 'assistant', '重复', 'tc-1', {_TS}, {_TS})"
            )
        conn.commit()


def test_0009_upgrades_old_db_without_tables(alembic_cfg, db_file):
    """旧库路径：0008 时代的库没有三表也没有 submitted_at → 0009 必须补出来。"""
    command.upgrade(alembic_cfg, BEFORE_0009)
    with sqlite3.connect(db_file) as conn:
        for table in ("assistant_messages", "report_comments", "conversations"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        if "submitted_at" in _review_columns(db_file):
            conn.execute("ALTER TABLE reviews DROP COLUMN submitted_at")
        conn.commit()

    command.upgrade(alembic_cfg, HEAD)

    assert ASSISTANT_TABLES <= _tables(db_file), f"旧库升级后缺表：{sorted(ASSISTANT_TABLES - _tables(db_file))}"
    assert "submitted_at" in _review_columns(db_file)


def test_0009_downgrade_removes_assistant_tables(alembic_cfg, db_file):
    """降级：三表消失 + reviews.submitted_at 列删除（batch_alter_table 对称）。"""
    command.upgrade(alembic_cfg, HEAD)
    command.downgrade(alembic_cfg, BEFORE_0009)

    left = ASSISTANT_TABLES & _tables(db_file)
    assert not left, f"AI 助手域表没删干净：{sorted(left)}"
    assert "submitted_at" not in _review_columns(db_file)


# ══ 旧库全链对账：0006–0011 的迁移分支 vs 模型 ══════════════════════════
# 0006–0011 引入的表（0005 时代的库没有；子表在前，防御性删除顺序）。
_TABLES_ADDED_AFTER_0005 = (
    "refresh_tokens",
    "document_stats",
    "document_versions",
    "documents",
    "report_comments",
    "assistant_messages",
    "conversations",
    "reviews",
    "materials",
    "file_nodes",
    "file_roots",
    "events",
    "captures",
    "search_index",
    "experience",
    "ranking_snapshot",
    "app_settings",
    "recurrences",
)

_0006_TO_0011_PREFIXES = ("0006_", "0007_", "0008_", "0009_", "0010_", "0011_")
_CREATE_TABLE_RE = re.compile(r"op\.create_table\(\s*[\"'](\w+)[\"']")
_VIRTUAL_TABLE_RE = re.compile(r"CREATE VIRTUAL TABLE (\w+)")


def _tables_created_by_migrations_0006_to_0011():
    """扫描 0006–0011 迁移源码的建表目标（op.create_table 字面量 + FTS5 虚表
    DDL），作为 _TABLES_ADDED_AFTER_0005 的独立标尺：漏登记的表不会被拆，
    建表分支被 has_table 守卫跳过，而对账因 0001 create_all 已按模型建好该表
    照样绿——拆除前后差集对漏登记无能为力（S-1 回放实证），只有源码能反查。"""
    versions = BACKEND / "app" / "db" / "migrations" / "versions"
    names = set()
    for path in sorted(versions.glob("*.py")):
        if not path.name.startswith(_0006_TO_0011_PREFIXES):
            continue
        source = path.read_text(encoding="utf-8")
        names.update(_CREATE_TABLE_RE.findall(source))
        names.update(_VIRTUAL_TABLE_RE.findall(source))
    return names


def test_0006_to_0011_old_db_migration_branches_match_models(alembic_cfg, db_file):
    """旧库全链对账：拆回 0005 时代再升 HEAD，0006–0011 的建表/补列/建索引
    分支必须全部真跑，且库内显式索引（name/unique/columns/partial）与列集合与模型
    精确一致。

    为什么需要这条（0004–0013 盲区排查结论）：干净链用例断言的是 0001
    create_all 按模型建出的产物；0006 的「旧库」用例原先不拆对象（守卫
    跳过，已在本文件 test_0006 补拆除）；0007/0008/0009 的 old-db 用例
    只断表/列存在；0010/0011 零用例。迁移侧 0006–0011 共 45 个索引名
    （create_index 去重后）的名字/参数此前零断言——实测 0006 索引名改
    _v2、0011 部分唯一 unique 关掉，全量测试仍绿。本用例按 origin='c'
    （显式 CREATE INDEX）对账四要素：索引名、unique 位、列序、部分谓词位
    （partial），另比模型表列集合；唯一约束的自动索引归表定义管，不在
    对账面。
    """
    # 静态标尺最先验：拆除列表必须与 0006–0011 迁移源码一一对应（评审 S-1）。
    # 漏登记的表不会被拆、建表分支被 has_table 守卫跳过，而对账因 0001
    # create_all 已按模型建好该表照样绿——回放实证：仅差集断言时删列表项仍绿
    sourced = _tables_created_by_migrations_0006_to_0011()
    listed = set(_TABLES_ADDED_AFTER_0005)
    assert sourced == listed, (
        "拆除列表与 0006–0011 迁移源码不一致：\n"
        f"  迁移有、列表漏登记：{sorted(sourced - listed)}\n"
        f"  列表多登记（拼错/多余？）：{sorted(listed - sourced)}"
    )
    command.upgrade(alembic_cfg, BEFORE_0006)
    # 拆前快照：列表里的表（search_index 除外——FTS5 虚表 0001 不建）必须都在
    # 旧库里，否则拼错的表名会被 DROP IF EXISTS 静默；拆后的差集断言虽能兜底，
    # 在动手前先报更早、定位更直接（评审 C-1）
    before = _tables(db_file)
    typo = set(_TABLES_ADDED_AFTER_0005) - before - {"search_index"}
    assert not typo, f"_TABLES_ADDED_AFTER_0005 里有旧库不存在的表名（拼错？）：{sorted(typo)}"
    with sqlite3.connect(db_file) as conn:
        for table in _TABLES_ADDED_AFTER_0005:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("DROP INDEX IF EXISTS ix_projects_client_uuid")
        project_cols = {r[1] for r in conn.execute("PRAGMA table_info(projects)")}
        if "client_uuid" in project_cols:
            conn.execute("ALTER TABLE projects DROP COLUMN client_uuid")
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        if "ext" in user_cols:
            conn.execute("ALTER TABLE users DROP COLUMN ext")
        # 登录三列也要拆：0006 的补列分支按列守卫，留着就永远跳过（评审 W-1）
        # 拆前先验子集：LOGIN_COLUMNS 与库列名漂移时交集为空、循环空转，
        # 0006 守卫照旧跳过且列对账仍绿（评审 C-2）
        assert LOGIN_COLUMNS <= user_cols, (
            f"旧库缺登录三列，拆列空转 → 0006 守卫会跳过：{sorted(LOGIN_COLUMNS - user_cols)}"
        )
        for column in sorted(LOGIN_COLUMNS & user_cols):
            conn.execute(f"ALTER TABLE users DROP COLUMN {column}")
        left_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")} & LOGIN_COLUMNS
        assert not left_cols, f"登录三列没拆干净（循环被改坏？）：{sorted(left_cols)}"
        conn.commit()
    # 拆除前后取差集：DROP TABLE IF EXISTS 对拼错静默、循环也可能带进列表外的表，
    # 实际拆除必须恰好等于列表减 search_index（search_index 本就不存在，不进差集）。
    # 漏登记这道题它答不了——循环按列表拆、两侧同时缺席差集恒等，由开头的迁移
    # 源码标尺兜住（S-1 回放实证：删列表项时仅差集断言仍绿）
    dropped = before - _tables(db_file)
    expected = set(_TABLES_ADDED_AFTER_0005) - {"search_index"}
    assert dropped == expected, (
        "拆除对象与 _TABLES_ADDED_AFTER_0005 不一致：\n"
        f"  少拆（拼错/漏登记？）：{sorted(expected - dropped)}\n"
        f"  多拆（列表外的表被删？）：{sorted(dropped - expected)}"
    )

    command.upgrade(alembic_cfg, HEAD)

    model_indexes = {}
    model_columns = {}
    for table_name, table in Base.metadata.tables.items():
        model_columns[table_name] = {c.name for c in table.columns}
        for ix in table.indexes:
            partial = ix.dialect_options["sqlite"].get("where") is not None
            model_indexes[ix.name] = (
                table_name,
                bool(ix.unique),
                tuple(c.name for c in ix.columns),
                partial,
            )

    actual_indexes = {}
    actual_columns = {}
    with sqlite3.connect(db_file) as conn:
        for table_name in _tables(db_file):
            actual_columns[table_name] = {r[1] for r in conn.execute(f"PRAGMA table_info('{table_name}')")}
            for row in conn.execute(f"PRAGMA index_list('{table_name}')"):
                name, unique, origin, partial = row[1], row[2], row[3], row[4]
                if origin != "c":
                    continue
                columns = [r[2] for r in conn.execute(f"PRAGMA index_info('{name}')")]
                actual_indexes[name] = (table_name, bool(unique), tuple(columns), bool(partial))

    missing = sorted(set(model_indexes) - set(actual_indexes))
    extra = sorted(set(actual_indexes) - set(model_indexes))
    common = model_indexes.keys() & actual_indexes.keys()
    mismatched = sorted(n for n in common if model_indexes[n] != actual_indexes[n])
    assert not missing and not extra and not mismatched, (
        "旧库升级 0006–0011 后与模型不一致：\n"
        f"  迁移缺（模型有、库没有）：{missing}\n"
        f"  迁移多（库有、模型没有）：{extra}\n"
        f"  参数漂移（模型 vs 库）：{[(n, model_indexes[n], actual_indexes[n]) for n in mismatched]}"
    )

    column_diffs = {}
    for table_name in sorted(model_columns):
        actual = actual_columns.get(table_name)
        if actual is None:
            column_diffs[table_name] = "table missing"
        elif model_columns[table_name] != actual:
            column_diffs[table_name] = {
                "model-only": sorted(model_columns[table_name] - actual),
                "db-only": sorted(actual - model_columns[table_name]),
            }
    assert not column_diffs, f"旧库升级后列集合与模型不一致：{column_diffs}"


# ══ TD-32：0012 规则词表迁 tasks（纯数据迁移）═══════════════════════
BEFORE_0012 = "0011_schedule_recurrences"

_LEGACY_RULES_DDL = (
    "CREATE TABLE IF NOT EXISTS workflow_rules ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " name TEXT NOT NULL,"
    " trigger TEXT NOT NULL,"
    " conditions TEXT DEFAULT '{}',"
    " actions TEXT DEFAULT '[]',"
    " active INTEGER DEFAULT 1,"
    " run_count INTEGER DEFAULT 0,"
    " last_run_at TEXT,"
    " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
)


def _seed_legacy_rules(path, rows):
    """workflow_rules 不在模型里（migration 链不建），按 repository.init_db 的形状手建。"""
    with sqlite3.connect(path) as conn:
        conn.execute(_LEGACY_RULES_DDL)
        for name, trigger, conditions, actions in rows:
            conn.execute(
                "INSERT INTO workflow_rules (name, trigger, conditions, actions)"
                " VALUES (?, ?, ?, ?)",
                (name, trigger, json.dumps(conditions), json.dumps(actions)),
            )
        conn.commit()


def _legacy_rules(path):
    with sqlite3.connect(path) as conn:
        return {
            row[0]: (row[1], json.loads(row[2]), json.loads(row[3]))
            for row in conn.execute(
                "SELECT name, trigger, conditions, actions FROM workflow_rules ORDER BY id"
            )
        }


def _seed_sample_rules(path):
    _seed_legacy_rules(
        path,
        [
            (
                "旧创建规则",
                "log_created",
                {"type": "todo", "min_duration_min": 25},
                [
                    {"kind": "set_type", "value": "doing"},
                    {"kind": "create_log", "title": "跟进", "type": "todo"},
                ],
            ),
            ("旧更新规则", "log_updated", {}, [{"kind": "notify", "value": "提醒"}]),
            ("旧状态规则", "type_changed", {}, [{"kind": "add_tag", "value": "x"}]),
            ("计时规则", "timer_stopped", {"priority": "urgent"}, [{"kind": "add_tag", "value": "t"}]),
        ],
    )


def test_0012_maps_legacy_rule_words_to_tasks(alembic_cfg, db_file):
    """升级：trigger / conditions / actions（含 create_log 的 type 字段）全部翻到 tasks 口径。"""
    command.upgrade(alembic_cfg, BEFORE_0012)
    _seed_sample_rules(db_file)

    command.upgrade(alembic_cfg, HEAD)

    rules = _legacy_rules(db_file)
    trigger, conditions, actions = rules["旧创建规则"]
    assert trigger == "task_created"
    assert conditions == {"status": "todo", "min_spent_min": 25}
    assert actions[0] == {"kind": "set_status", "value": "doing"}
    assert actions[1] == {"kind": "create_task", "title": "跟进", "status": "todo"}
    assert rules["旧更新规则"][0] == "task_updated"
    assert rules["旧状态规则"][0] == "status_changed"
    # 名字不变的触发词与无关条件一根手指都不能碰
    assert rules["计时规则"][0] == "timer_stopped"
    assert rules["计时规则"][1] == {"priority": "urgent"}


def test_0012_rerun_is_idempotent(alembic_cfg, db_file):
    """版本号拨回 0011 再升：已映射过的行不能被二次翻转。"""
    command.upgrade(alembic_cfg, BEFORE_0012)
    _seed_sample_rules(db_file)
    command.upgrade(alembic_cfg, HEAD)
    first = _legacy_rules(db_file)

    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_0012,))
        conn.commit()
    command.upgrade(alembic_cfg, HEAD)

    assert _legacy_rules(db_file) == first, "重跑把规则词表又改了一遍"


def test_0012_downgrade_restores_legacy_words(alembic_cfg, db_file):
    """降级：映射反向还原（status→type、create_task→create_log）。"""
    command.upgrade(alembic_cfg, BEFORE_0012)
    _seed_sample_rules(db_file)
    command.upgrade(alembic_cfg, HEAD)

    command.downgrade(alembic_cfg, BEFORE_0012)

    rules = _legacy_rules(db_file)
    trigger, conditions, actions = rules["旧创建规则"]
    assert trigger == "log_created"
    assert conditions == {"type": "todo", "min_duration_min": 25}
    assert actions[0] == {"kind": "set_type", "value": "doing"}
    assert actions[1] == {"kind": "create_log", "title": "跟进", "type": "todo"}
    assert rules["旧更新规则"][0] == "log_updated"
    assert rules["旧状态规则"][0] == "type_changed"


# ══ TD-22：users↔groups FK 环（use_alter + 命名约束打穿）═════════════
TD22_FK = "fk_groups_leader_id_users"


def test_td22_leader_fk_stays_inline_on_sqlite(db_file):
    """SQLite 路径：use_alter 的 FK 被方言照常内联（约束不丢），drop_all 也不再有环警告。

    SQLAlchemy 若改变 SQLite 方言对 use_alter 的处理导致 FK 静默丢失，第二条断言立刻红。
    """
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        Base.metadata.create_all(engine)
        create_warn = [str(w.message) for w in caught if "Can't sort tables" in str(w.message)]
    with engine.connect() as conn:
        ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'groups'")).scalar()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        Base.metadata.drop_all(engine)
        drop_warn = [str(w.message) for w in caught if "Can't sort tables" in str(w.message)]
    engine.dispose()

    assert not create_warn, f"建表又出现环排序警告：{create_warn}"
    assert TD22_FK in (ddl or ""), "groups.leader_id 的 FK 在 SQLite 建表 DDL 里丢了"
    assert not drop_warn, f"删表又出现环排序警告：{drop_warn}"
    assert not _tables(db_file), "drop_all 后残留表"


def test_td22_pg_ddl_breaks_cycle_with_named_constraint():
    """PG 路径（mock）：先建 groups → 再建 users → 末尾命名 ALTER 补 leader FK。

    用 to_metadata 把两表拷进独立 MetaData 做隔离：实测同进程内 PG mock 的 create_all
    会经跨方言语句缓存串扰全局 Base.metadata（随后的 SQLite 编译沿用 PG 结果），
    直接拿全局 metadata 跑会把同文件上面的 SQLite 用例带脏。
    """
    md = MetaData()
    for name in ("groups", "users"):
        Base.metadata.tables[name].to_metadata(md)
    statements: list[str] = []

    def executor(sql, *args, **kwargs):
        statements.append(" ".join(str(sql.compile(dialect=engine.dialect)).split()))

    engine = create_mock_engine("postgresql://", executor)
    md.create_all(engine, checkfirst=False)

    creates = [s for s in statements if s.startswith("CREATE TABLE")]
    groups_at = next(i for i, s in enumerate(creates) if s.startswith("CREATE TABLE groups"))
    users_at = next(i for i, s in enumerate(creates) if s.startswith("CREATE TABLE users"))
    assert groups_at < users_at, f"环没被打穿，建表顺序不对：{creates}"
    alters = [s for s in statements if s.startswith("ALTER TABLE")]
    assert any(s.startswith(f"ALTER TABLE groups ADD CONSTRAINT {TD22_FK}") for s in alters), (
        f"leader FK 没有以命名 ALTER 出现：{alters}"
    )


# ══ 等价性闸门：自动 stamp 的安全前提（模型 == 迁移 head）═════════════


def test_models_match_migration_head(alembic_cfg, db_file):
    """全新空库自动 stamp head 的前提：迁移链应用后的库必须与当前模型不冲突。

    否则 create_all 建出的库被 stamp 成 head 后，与真实迁移库不等价——
    2026-12 事故的同型变体：fake 从「503 假死」变成「200 假绿」。
    `command.check` 即 `alembic check` 的编程接口，能抓迁移显式 DDL 与模型的
    列/类型层面冲突：迁移多建列、模型有列库里没有、类型不一致、模型表缺失。
    效力边界（评审实测）：0001_baseline 的 upgrade 本身就是当前模型 create_all，
    起点自证循环，「模型加列/加表却漏写迁移」探测不到；env.py 的 include_object
    豁免「库里有、模型没有」的表，raw DDL 表（如 FTS5 search_index）也不比对——
    后者（C 类）由下方的结构反向断言用例兜底；「模型漏写迁移」方向仍靠迁移评审。
    """
    command.upgrade(alembic_cfg, HEAD)
    command.check(alembic_cfg)


# 迁移链合法产生的非模型表（反向断言的固定白名单）：
# - alembic 自管的版本表；
# - SQLite 内部表 sqlite_sequence（AUTOINCREMENT 记账，口径同
#   app.db.migration_status._IGNORED_TABLES）；
# - 0004/0005 回填审计的 _migration_*：0004 恒建；0005 的 log/rule 两张仅在
#   legacy 表（log_entries / workflow_rules）存在时才建（has_table 守卫），
#   且配置时区（settings.local_timezone，默认 Asia/Shanghai）在迁移时刻偏移
#   为 0 时（如 LOCAL_TIMEZONE=UTC，或冬季的 Europe/London），_shift() 直接
#   短路，三张一张都不建——条目语义是「允许」而非「应然」，按 0005 审计表
#   的可能命名集合收全，为将来旧库形态用例预留；当前用例只跑干净链路径，
#   log/rule 这两个名字不会出现（task 一张照建）。若将来支持旧库形态（预建
#   legacy 表），需同步把 env.py 的 LEGACY_TABLES 口径纳入本用例过滤，否则
#   断言仍会因 5 张 legacy 表误报；
# - 0007 以 raw DDL 建的 FTS5 虚表及其影子表走前缀匹配，不写死影子表名
#   （search_index_config/content/data/docsize/idx，随 SQLite 版本可能有出入）。
_NON_MODEL_TABLES = {
    "alembic_version",
    "sqlite_sequence",
    "_migration_0004_backfill",
    "_migration_0005_log_timer",
    "_migration_0005_rule_timer",
    "_migration_0005_task_timer",
}


def _is_fts5_table(name):
    return name == "search_index" or name.startswith("search_index_")


def _schema_objects(path):
    """sqlite_master 的 {(对象名, 类型)} 集合（table / view / trigger，index 除外）。

    用 (name, type) 元组而非 {name: type} 字典：触发器与表各自独立命名、允许同名，
    同名两行在字典里会互相覆盖——触发器建得晚则表被折叠成「模型多出」，
    表建得晚则触发器直接消失（假绿）；元组键两种顺序都留得下。
    """
    with sqlite3.connect(path) as conn:
        return {
            (r[0], r[1])
            for r in conn.execute(
                "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view', 'trigger')"
            )
        }


def test_migration_schema_matches_models_exactly(alembic_cfg, db_file):
    """结构反向断言：迁移链建出的表必须与模型（+白名单）精确相等，视图与触发器必须为空。

    堵 C 类漂移盲区：env.py 的 include_object 豁免「库里有、模型没有」的表，
    `command.check`（上一条用例）对此永远绿灯；这里直接对 sqlite_master 清单
    做集合比对，迁移多建、模型没有的表会原形毕露。白名单只收合法非模型产物
    （见 _NON_MODEL_TABLES 与 FTS5 前缀）——新增条目必须是一次人过目迁移、
    确认该表应该存在的结果。
    视图/触发器：SQLAlchemy 模型不管理，迁移链当前也不产出（0 个），出现即
    视为 C 类同族漂移，不设白名单；将来确有需要再登记。
    反向（模型多出、迁移没建）这里抓不到：0001_baseline 起点是 create_all
    当前模型，两边天然同时多出（自证循环），仍靠迁移评审兜底。
    """
    command.upgrade(alembic_cfg, HEAD)
    objects = _schema_objects(db_file)
    actual = {
        name
        for name, typ in objects
        if typ == "table" and name not in _NON_MODEL_TABLES and not _is_fts5_table(name)
    }
    expected = set(Base.metadata.tables)
    extra = sorted(actual - expected)
    missing = sorted(expected - actual)
    extra_objects = sorted({name for name, typ in objects if typ in ("view", "trigger")})
    assert not extra and not missing and not extra_objects, (
        f"迁移链与模型结构不一致\n"
        f"  库多余（C 类漂移或白名单缺失）：{extra}\n"
        f"  模型多出（漏写迁移？）：{missing}\n"
        f"  视图/触发器（模型不管理，出现即漂移）：{extra_objects}"
    )


def test_offline_sql_renders_full_chain(alembic_cfg):
    """全链 `alembic upgrade --sql` 必须能离线渲染（建议 4 回归）。

    0002/0003 在离线 --sql 下整段跳过（读行逻辑无法在 MockConnection 上渲染；
    全链渲染时 0003 的索引由 0001 的 create_all 随当前模型带出）。修复前
    `sa.inspect(MockConnection)` 在 0002 升级、0003 升级/降级各抛
    NoInspectionAvailable。本用例只锁「渲染不炸 + 关键 DDL 在场」，不校
    数据段语义；将来新增迁移若误用 inspect/读行，这里会先红。
    """
    buf = io.StringIO()
    alembic_cfg.output_buffer = buf
    command.upgrade(alembic_cfg, HEAD, sql=True)
    sql = buf.getvalue()
    # 0001 的 create_all 照常出 DDL：MockConnection 的 _run_ddl_visitor 强制 checkfirst=False
    assert "CREATE TABLE tasks" in sql
    # 0003 被跳过的部分唯一索引只由 0001 create_all 带出一次——0003 离线再补建
    # 即口径重复（用 ON + 空格做后缀锚定，防 _v2 类前缀假阳性）
    assert sql.count("CREATE UNIQUE INDEX uq_project_owner_name_active ON ") == 1
    # 末版本标记在场：0004..0013 全部渲染完成
    assert "UPDATE alembic_version SET version_num='0013_tag_unification'" in sql

    # 降级侧：0003/0002 的 downgrade 修复前同样抛 NoInspectionAvailable
    buf2 = io.StringIO()
    alembic_cfg.output_buffer = buf2
    command.downgrade(alembic_cfg, "0003:0002", sql=True)
    command.downgrade(alembic_cfg, "0002:0001", sql=True)
    sql2 = buf2.getvalue()
    # 两段各自的版本标记都在：防「静默渲染空」仍绿
    assert "SET version_num='0002_data_bridge'" in sql2
    assert "SET version_num='0001_baseline'" in sql2


# ══ TD-36：三域 tags 并轨（0013）═════════════════════════════════════
BEFORE_0013 = "0012_workflow_tasks_model"
TAG_TABLES = (
    ("materials", "material_tags", "material_id"),
    ("documents", "document_tags", "document_id"),
    ("experience", "experience_tags", "experience_id"),
)


def _simulate_pre_td36(db_file):
    """复刻 TD-36 前的真实库：三域有 tags 逗号串列、无关联表。"""
    with sqlite3.connect(db_file) as conn:
        for table, link, _fk in TAG_TABLES:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN tags VARCHAR(200)")
            conn.execute(f"DROP TABLE IF EXISTS {link}")
        conn.execute(
            "INSERT INTO materials (kind, title, tags, source, status, owner_id,"
            " created_at, updated_at, version) VALUES ('note', '带标签资料', ' a, b ,,a ',"
            " 'manual', 'inbox', 1, '2026-12-01 08:00:00', '2026-12-01 08:00:00', 1)"
        )
        conn.execute(
            "INSERT INTO materials (kind, title, tags, source, status, owner_id,"
            " created_at, updated_at, version) VALUES ('note', '空串资料', '   ',"
            " 'manual', 'inbox', 1, '2026-12-01 08:00:00', '2026-12-01 08:00:00', 1)"
        )
        conn.execute(
            "INSERT INTO documents (title, body, status, tags, owner_id, created_at,"
            " updated_at, version) VALUES ('长标签文档', '', 'draft', ?, 1,"
            " '2026-12-01 08:00:00', '2026-12-01 08:00:00', 1)",
            ("z" * 60 + ",正常标签",),
        )
        conn.execute(
            "INSERT INTO experience (kind, title, body, source, status, tags, owner_id,"
            " created_at, updated_at, version) VALUES ('pitfall', '无标签经验', '',"
            " 'manual', 'active', NULL, 1, '2026-12-01 08:00:00', '2026-12-01 08:00:00', 1)"
        )
        conn.commit()


def test_0013_backfills_legacy_comma_tags_and_drops_columns(alembic_cfg, db_file):
    """升级：旧逗号串 → 关联表（清洗/截断/去重）；旧列删除；不记 change_log。"""
    command.upgrade(alembic_cfg, BEFORE_0013)
    _simulate_pre_td36(db_file)

    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        for table, _link, _fk in TAG_TABLES:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")}
            assert "tags" not in cols, f"{table}.tags 没有被删掉"

        names = [
            r[0]
            for r in conn.execute(
                "SELECT t.name FROM material_tags l JOIN tags t ON t.id = l.tag_id"
                " JOIN materials m ON m.id = l.material_id WHERE m.title = '带标签资料'"
                " ORDER BY t.name"
            )
        ]
        assert names == ["a", "b"], f"拆串/清洗结果不对：{names}"

        reuse = conn.execute(
            "SELECT COUNT(*) FROM tags WHERE name = 'a' AND owner_id = 1"
        ).fetchone()[0]
        assert reuse == 1, "同 owner 同名标签应复用 tags 行"

        blank = conn.execute(
            "SELECT COUNT(*) FROM material_tags l JOIN materials m ON m.id = l.material_id"
            " WHERE m.title = '空串资料'"
        ).fetchone()[0]
        assert blank == 0, "空白标签串不该产生关联行"

        doc_names = sorted(
            r[0]
            for r in conn.execute(
                "SELECT t.name FROM document_tags l JOIN tags t ON t.id = l.tag_id"
            )
        )
        assert doc_names == sorted(["z" * 40, "正常标签"]), f"超长标签未截断 40：{doc_names}"

        exp_links = conn.execute("SELECT COUNT(*) FROM experience_tags").fetchone()[0]
        assert exp_links == 0, "NULL 标签串不该产生关联行"

        logs = conn.execute("SELECT COUNT(*) FROM change_log").fetchone()[0]
        assert logs == 0, "存储形态治理不该记 change_log"


def test_0013_rerun_is_idempotent(alembic_cfg, db_file):
    """版本号拨回 0012 再升：列已删 → 回填跳过；重跑不重复写 tags/关联行。"""
    command.upgrade(alembic_cfg, BEFORE_0013)
    _simulate_pre_td36(db_file)
    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (BEFORE_0013,))
        conn.commit()
    command.upgrade(alembic_cfg, HEAD)

    with sqlite3.connect(db_file) as conn:
        dup = conn.execute(
            "SELECT COUNT(*) FROM tags WHERE name IN ('a', 'b') AND owner_id = 1"
        ).fetchone()[0]
        links = conn.execute("SELECT COUNT(*) FROM material_tags").fetchone()[0]
    assert dup == 2, f"重跑多写了 tags 行：{dup}"
    assert links == 2, f"重跑多写了关联行：{links}"


def test_0013_downgrade_restores_comma_column(alembic_cfg, db_file):
    """降级：重建 tags 列并从关联表拼回逗号串；再升级可从拼回的列重新回填。"""
    command.upgrade(alembic_cfg, BEFORE_0013)
    _simulate_pre_td36(db_file)
    command.upgrade(alembic_cfg, HEAD)

    command.downgrade(alembic_cfg, BEFORE_0013)

    with sqlite3.connect(db_file) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info('materials')")}
        assert "tags" in cols, "降级没把 tags 列加回来"
        restored = conn.execute(
            "SELECT tags FROM materials WHERE title = '带标签资料'"
        ).fetchone()[0]
        assert restored == "a,b", f"回退拼串不对：{restored!r}"
        left = _tables(db_file)
        assert not {"material_tags", "document_tags", "experience_tags"} & left, "降级残留关联表"

    # 再升一次：整链可反复（从拼回的列重建关联行）
    command.upgrade(alembic_cfg, HEAD)
    with sqlite3.connect(db_file) as conn:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT t.name FROM material_tags l JOIN tags t ON t.id = l.tag_id"
                " JOIN materials m ON m.id = l.material_id WHERE m.title = '带标签资料'"
                " ORDER BY t.name"
            )
        ]
    assert names == ["a", "b"], f"往返后回填结果不对：{names}"
