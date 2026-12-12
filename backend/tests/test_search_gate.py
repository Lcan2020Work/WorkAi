"""搜索索引闸门对账（TD-35）：`search_service.audit` 的 id 级判定与修复闭环。

与 test_search.py 互补：那边锁 HTTP 搜索行为，这里锁闸门口径——
绕过服务层的直写 → missing（搜索丢结果）；漏清的旧行 → orphan（幽灵命中）；
reindex_all 全量收敛后复查归零（与 check_search_index.py --fix 同一路径）。
"""

ENTITIES = ("task", "capture", "material", "file", "review", "document", "experience")


def _audit():
    from app.db.uow import UnitOfWork
    from app.services.search_service import audit

    with UnitOfWork() as uow:  # 只读查询，退出时 commit 无副作用
        return audit(uow)


def _reindex():
    from app.db.uow import UnitOfWork
    from app.services.search_service import reindex_all

    with UnitOfWork() as uow:
        return reindex_all(uow)


def _assert_clean(report):
    assert set(report) == set(ENTITIES)
    for entity in ENTITIES:
        r = report[entity]
        assert r["missing"] == [], f"{entity} 索引缺席 {r['missing']}"
        assert r["orphan"] == [], f"{entity} 幽灵行 {r['orphan']}"
        assert r["malformed"] == [], f"{entity} entity_id 脏行 {r['malformed']}"


def test_clean_db_audits_all_seven_entities(db):
    """空库：七域各自 expected=actual=0，报告键与 ENTITIES 完整对应。"""
    _assert_clean(_audit())


def test_bypass_write_is_missing_and_reindex_repairs(db):
    """模拟桥接/脚本直写：实体在、索引缺 → missing；全量重建后归零。"""
    from app.db.engine import new_session
    from app.db.models import Task

    session = new_session()
    try:
        row = Task(title="对账缺席丁", status="todo", priority="important")
        session.add(row)
        session.commit()
        task_id = row.id
    finally:
        session.close()

    report = _audit()
    assert report["task"]["missing"] == [task_id]
    assert report["task"]["expected"] == report["task"]["actual"] + 1

    counts = _reindex()
    assert counts["task"] >= 1
    _assert_clean(_audit())


def test_ghost_index_row_is_orphan_and_reindex_clears(db):
    """漏调 drop_row 的旧行：实体已删、索引仍在 → orphan（幽灵结果）；重建后归零。"""
    from sqlalchemy import text

    from app.db.engine import new_session

    session = new_session()
    try:
        session.execute(
            text(
                "INSERT INTO search_index(entity, entity_id, owner_id, title, body) "
                "VALUES ('material', '999', '', '幽灵', '幽灵')"
            )
        )
        session.commit()
    finally:
        session.close()

    report = _audit()
    assert report["material"]["orphan"] == [999]
    assert report["material"]["actual"] == report["material"]["expected"] + 1

    _reindex()
    _assert_clean(_audit())