"""projects 按名归类的回归网（2026-12-01 生产事故）。

被测缺陷：`get_or_create_by_name` 用 `scalar_one_or_none()` 按名取项目，而 projects
只有 `UNIQUE(code)`，`(owner_id, name)` 没有任何唯一保证 → 并发 get-or-create 静默写出
两行同名（实测 id=7/8「冒烟项目」，相差 42ms）后，**该项目每一次建单都 500**，
且异常被全局处理器吞成 `INTERNAL_ERROR {}`，不手工改库永远好不了。

这里锁两层：仓储层要能容忍既成事实的脏数据；schema 层要阻止新的脏数据产生，
同时不给软删留坑（软掉项目后重建同名必须允许）。

后半段是 **TD-27**（2026-12-02 登记）：`stats()` 的进度分母含 `note`/`archived`，
导致项目进度环系统性虚低——[工作中心.md §四.4](../../docs/30-PRODUCT/工作中心.md)
要求「1 条 done + 1 条 note → `progress == 1.0`」而不是 `0.5`。
"""

import sqlite3
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.engine import new_session, session_scope
from app.db.models import Project, Task
from app.repositories.project_repo import ProjectRepository
from app.modules.work.task_repo import TaskRepository

TASKS = "/api/v1/tasks"
DUP_NAME = "重复项目"
INDEX = "uq_project_owner_name_active"


def _seed_duplicate_projects(path, owner_id, name=DUP_NAME):
    """直接建两行同名——先摘掉唯一索引，复刻「索引上线之前的老库」。

    这正是线上出现重复的那副样子，不能靠模型层的声明糊过去。
    """
    with sqlite3.connect(path) as conn:
        conn.execute(f"DROP INDEX IF EXISTS {INDEX}")
        for _ in range(2):
            conn.execute(
                "INSERT INTO projects (name, status, owner_id, created_at, updated_at, version)"
                " VALUES (?, 'active', ?, '2026-12-01 08:51:18', '2026-12-01 08:51:18', 1)",
                (name, owner_id),
            )
        conn.commit()
        return [r[0] for r in conn.execute("SELECT id FROM projects WHERE name = ? ORDER BY id", (name,))]


def _count_projects(path, name):
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT COUNT(*) FROM projects WHERE name = ?", (name,)).fetchone()[0]


def test_get_or_create_survives_duplicate_rows(db, owner_id):
    """有重复行时必须照常返回一个项目，而不是抛 MultipleResultsFound。"""
    ids = _seed_duplicate_projects(db, owner_id)
    assert len(ids) == 2

    with session_scope() as s:
        got = ProjectRepository(s).get_or_create_by_name(DUP_NAME, owner_id)  # 旧实现在这里就炸
    assert got is not None and got.id == ids[0], "取不到项目 → 建单要么 500 要么丢归属"


def test_get_or_create_is_stable_across_calls(db, owner_id):
    """多次调用要落到同一行。

    没有 `order_by(id).limit(1)` 时，重复行之间的选取是不确定的，
    同一批任务会被劈到两个同名项目下——用户看到的是「项目列表里莫名多了一个」。
    """
    ids = _seed_duplicate_projects(db, owner_id)
    with session_scope() as s:
        repo = ProjectRepository(s)
        picked = {repo.get_or_create_by_name(DUP_NAME, owner_id).id for _ in range(3)}
    assert picked == {ids[0]}, f"同名项目在重复行之间漂移：{picked}"


def test_unknown_name_still_creates_once(db, owner_id):
    """容错不能顺手改掉正常路径：没建过就该建，且第二次复用而不是再建一条。"""
    with session_scope() as s:
        repo = ProjectRepository(s)
        first = repo.get_or_create_by_name("全新项目", owner_id)
        second = repo.get_or_create_by_name("全新项目", owner_id)
        assert first.id == second.id
    # 另一个连接去数：只有真的提交过才算数，光 flush 停在事务里是假绿
    assert _count_projects(db, "全新项目") == 1, "get-or-create 退化成每次新建，项目列表会长出一堆同名"


def test_empty_name_is_not_a_project(db, owner_id):
    """空串/纯空格归到「无项目」，不能凭空造出一个空白项目名。"""
    with session_scope() as s:
        repo = ProjectRepository(s)
        assert repo.get_or_create_by_name("", owner_id) is None
        assert repo.get_or_create_by_name("   ", owner_id) is None
    assert _count_projects(db, "") == 0


def test_active_name_is_unique(db, owner_id):
    """索引真的在挡：绕过仓储直接插第二行活跃同名必须失败。"""
    with session_scope() as s:
        ProjectRepository(s).get_or_create_by_name("唯一性项目", owner_id)

    # 这里不走 session_scope/savepoint：本用例验的是索引本身，直接 flush 就够；
    # 预期内的事务污点交给 close() 丢弃（套着 session_scope 会在收尾 commit 时
    # 撞 PendingRollbackError，报的就不是索引而是事务状态了）。
    dirty = new_session()
    try:
        dirty.add(Project(name="唯一性项目", owner_id=owner_id))
        with pytest.raises(IntegrityError):
            dirty.flush()
    finally:
        dirty.close()


def test_soft_deleted_name_can_be_reused(db, owner_id):
    """软删项目后重建同名必须放行。

    用普通 UniqueConstraint 而不是部分索引就会在这里翻车：用户删掉项目再建同名，
    是一个完全正常的操作，不该变成 500。
    """
    with session_scope() as s:
        repo = ProjectRepository(s)
        project = repo.get_or_create_by_name("删过又建", owner_id)
        repo.soft_delete(project)
        dead_id = project.id

    with session_scope() as s:
        fresh = ProjectRepository(s).get_or_create_by_name("删过又建", owner_id)
        assert fresh is not None and fresh.id != dead_id, "软删没释放名字，或复用了一条墓碑行"


def test_create_task_does_not_500_on_dirty_projects(client, db, owner_id):
    """端到端：脏库存在时，接口仍然必须建得成单（这条就是当天 500 的现场）。"""
    _seed_duplicate_projects(db, owner_id)

    resp = client.post(TASKS, json={"title": "重复项目下的新任务", "project": DUP_NAME})
    assert resp.status_code in (200, 201), f"同名重复又把建单打回 500：{resp.status_code} {resp.text[:200]}"
    assert resp.json()["data"]["project"] == DUP_NAME


# ══ TD-27：项目进度分母 ══════════════════════════════════════════════════

TODAY = date(2026, 12, 2)
OVERDUE_DAY = date(2026, 11, 28)
PROJ = "进度项目"


def _seed_tasks(session, owner_id, project_name, specs):
    """按 (标题, 状态, work_date, due_date, spent_min) 批量建任务，返回 (project_id, {标题: id})。"""
    project = ProjectRepository(session).get_or_create_by_name(project_name, owner_id)
    repo = TaskRepository(session)
    ids = {}
    for title, status, work_date, due_date, spent in specs:
        task = repo.create(
            owner_id,
            {
                "title": title,
                "status": status,
                "work_date": work_date,
                "due_date": due_date,
                "spent_min": spent,
                "project_id": project.id,
            },
        )
        ids[title] = task.id
    return project.id, ids


def _seed_stats_fixture(session, owner_id):
    """一组能把「该进分母」与「不该进分母」区分开的种子，四个漏点各踩一条。

    期望值（today=2026-12-02）：total 4（done/doing/blocked/todo）、done 1、
    overdue 2、spent_min 155（含 note 20 + archived 15，不含跨项目 5 与墓碑 7）。
    旧实现下 total 会是 6、progress 会是 1/6。
    """
    project_id, ids = _seed_tasks(
        session,
        owner_id,
        PROJ,
        [
            ("交付方案", "done", date(2026, 11, 27), None, 90),
            ("在做的", "doing", date(2026, 12, 1), None, 30),  # due 空 → 按 work_date 判逾期
            ("卡在接口", "blocked", TODAY, None, 0),
            ("早该交付", "todo", TODAY, OVERDUE_DAY, 0),  # due 已过 → 逾期
            ("随手记一笔", "note", date(2026, 11, 20), None, 20),
            ("归档的旧事", "archived", date(2026, 11, 20), None, 15),
        ],
    )
    _seed_tasks(
        session,
        owner_id,
        PROJ + "·对照",
        [
            ("别的项目", "todo", date(2026, 11, 20), None, 5),
        ],
    )
    dead = TaskRepository(session).create(
        owner_id,
        {
            "title": "删掉的",
            "status": "todo",
            "work_date": date(2026, 11, 20),
            "spent_min": 7,
            "project_id": project_id,
        },
    )
    TaskRepository(session).soft_delete(dead)
    ids["_deleted"] = dead.id
    return project_id, ids


def _sql_count(session, project_id, where_sql):
    """独立手写一遍 SQL 作对照组（不用仓储的代码，避免自证）。"""
    return session.execute(
        text("SELECT COUNT(*) FROM tasks WHERE deleted_at IS NULL AND project_id = :pid AND " + where_sql),
        {"pid": project_id},
    ).scalar_one()


@pytest.mark.parametrize("extra_status", ["note", "archived"])
def test_progress_ignores_note_and_archived(db, owner_id, extra_status):
    """文档钉死的验收口径：1 条 done + 1 条非进度行 → 进度就是 100%，不是 50%。"""
    with session_scope() as s:
        pid, _ = _seed_tasks(
            s,
            owner_id,
            f"单完成项目-{extra_status}",
            [
                ("唯一完成的", "done", TODAY, None, 45),
                ("非进度行", extra_status, TODAY, None, 30),
            ],
        )
        stats = ProjectRepository(s).stats(pid, owner_id)
    assert stats["total"] == 1, f"{extra_status} 进了分母：{stats}"
    assert stats["progress"] == 1.0, f"{extra_status} 把进度稀释成 {stats['progress']}"


def test_denominator_and_breakdown(db, owner_id):
    """total 只数 todo/doing/blocked/done，且与一条独立 SQL 对得上。"""
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        stats = ProjectRepository(s).stats(pid, owner_id)
        expect_total = _sql_count(s, pid, "status NOT IN ('note','archived')")
        expect_done = _sql_count(s, pid, "status = 'done'")

    assert stats["total"] == expect_total == 4, f"分母含 note/archived：{stats}"
    assert stats["done"] == expect_done == 1
    assert (stats["doing"], stats["blocked"]) == (1, 1)
    assert stats["progress"] == 1 / 4, f"progress={stats['progress']}，期望 0.25"


def test_spent_min_still_counts_every_visible_row(db, owner_id):
    """分母收窄 ≠ 投入收窄：随笔/归档上花的时间是真发生过的，必须继续累计。

    这条在旧实现下也是绿的——它是**护栏**，防后面有人“顺手”把同一个 NOT IN
    加到 spent_min 上，把「这个项目花了多久」也算少了。
    """
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        stats = ProjectRepository(s).stats(pid, owner_id)
    assert stats["spent_min"] == 90 + 30 + 0 + 0 + 20 + 15, f"投入被分母改动波及：{stats}"


def test_restored_tombstone_enters_denominator(db, owner_id):
    """只验“墓碑不进数”容易误伤，这里反过来验恢复后它必须回来（total 4 → 5）。

    取行用 `session.get(Task, id)` 而不是 `TaskRepository.get()`：后者本身就过滤
    `deleted_at IS NULL`，拿不到墓碑——而恢复操作的前提恰恰是能找到它。
    """
    with session_scope() as s:
        pid, ids = _seed_stats_fixture(s, owner_id)
        repo = ProjectRepository(s)
        assert repo.stats(pid, owner_id)["total"] == 4
        dead = s.get(Task, ids["_deleted"])
        assert dead is not None, "墓碑行本体都取不到，下面的断言就是假的"
        TaskRepository(s).restore(dead)
        assert repo.stats(pid, owner_id)["total"] == 5, "软删排除做过头了，恢复的行回不来"


def test_other_owner_sees_nothing(db, owner_id):
    """跨 owner 不能漏数：传错 owner_id 时给「没有数据」而不是别人的数字。"""
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        stats = ProjectRepository(s).stats(pid, owner_id + 1000)
    assert (stats["total"], stats["done"], stats["spent_min"]) == (0, 0, 0)
    assert stats["progress"] is None


def test_empty_project_progress_is_none_not_zero(db, owner_id):
    """零分母 → None（前端「—」）：显示 0% 等于宣称“一条都没做完”，那是假结论。"""
    with session_scope() as s:
        pid = ProjectRepository(s).get_or_create_by_name("空项目", owner_id).id
        stats = ProjectRepository(s).stats(pid, owner_id)
    assert stats["total"] == 0
    assert stats["progress"] is None, f"无分母却给了数值进度：{stats['progress']}"
    assert stats["spent_min"] == 0


@pytest.mark.parametrize(
    "today,expected",
    [
        (TODAY, 2),  # doing（按 work_date）+ todo（按 due_date）
        (date(2026, 12, 1), 1),  # doing 当天不算逾期，只剩 due 已过的 todo
        (date(2026, 11, 25), 0),  # 比所有日期都早 → 无逾期
    ],
)
def test_overdue_count(db, owner_id, today, expected):
    """逾期 = OPEN 且 `COALESCE(due_date, work_date) < today`，done/note 过期也不算。"""
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        stats = ProjectRepository(s).stats(pid, owner_id, today=today)
    assert stats["overdue_count"] == expected, f"today={today} → {stats['overdue_count']}，期望 {expected}"


def test_overdue_count_is_none_when_today_not_given(db, owner_id):
    """没传 today 就是「没算」→ None：降级成 0 会伪装成“一条都没逾期”。"""
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        stats = ProjectRepository(s).stats(pid, owner_id)
    assert stats["overdue_count"] is None


def test_malformed_today_is_loud(db, owner_id):
    """坏日期必须抛，不能被 SQLite 的字典序比较侥幸吞掉（同 TD-25 的教训）。"""
    with session_scope() as s:
        pid, _ = _seed_stats_fixture(s, owner_id)
        with pytest.raises(ValueError):
            ProjectRepository(s).stats(pid, owner_id, today="2026-13-99")
