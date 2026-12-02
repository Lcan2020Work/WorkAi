"""projects 按名归类的回归网（2026-12-01 生产事故）。

被测缺陷：`get_or_create_by_name` 用 `scalar_one_or_none()` 按名取项目，而 projects
只有 `UNIQUE(code)`，`(owner_id, name)` 没有任何唯一保证 → 并发 get-or-create 静默写出
两行同名（实测 id=7/8「冒烟项目」，相差 42ms）后，**该项目每一次建单都 500**，
且异常被全局处理器吞成 `INTERNAL_ERROR {}`，不手工改库永远好不了。

这里锁两层：仓储层要能容忍既成事实的脏数据；schema 层要阻止新的脏数据产生，
同时不给软删留坑（软掉项目后重建同名必须允许）。
"""
import sqlite3

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.engine import new_session, session_scope
from app.db.models import Project
from app.repositories.project_repo import ProjectRepository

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
        return [r[0] for r in conn.execute(
            "SELECT id FROM projects WHERE name = ? ORDER BY id", (name,))]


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
