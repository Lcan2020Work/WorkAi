"""TD-25：`list_page` 的 `total` 必须跟着过滤条件走。

被测缺陷（2026-12-02 登记进 SYSTEM.md §七）：`total_stmt` 只带 `owner_id + deleted_at`，
把 status / priority / project / work_date / keyword / only_key 全忽略了。后果不是数字
略偏，而是**任何过滤下的「共 N 条」其实都在数全库**——首屏卡片说「今日待办 1」、明细页
说「共 3 条」，用户的结论是「数据错了」。

这条同时是 [工作中心.md §八.2](../../docs/30-PRODUCT/工作中心.md) 一致性验收的前置：
卡片数字必须等于 `GET /tasks` 同谓词的 count，而 count 就来自这里的 `total`。
"""

from datetime import date

import pytest
from sqlalchemy import text

from app.db.engine import session_scope
from app.repositories.project_repo import ProjectRepository
from app.modules.work.task_repo import TaskRepository, _as_status_list

TASKS = "/api/v1/tasks"

# 一套能同时区分 6 个状态、日期边界、关键字、重点位、项目的种子数据
DAY_EARLY = date(2026, 11, 27)
DAY_MID = date(2026, 12, 1)
DAY_LATE = date(2026, 12, 2)
DAY_OLDEST = date(2026, 11, 20)


def _seed(session, owner_id):
    """建 6 条可见任务 + 1 条墓碑，返回 `{标题: id}` 与两个项目 id。"""
    repo = TaskRepository(session)
    proj_a = ProjectRepository(session).get_or_create_by_name("项目甲", owner_id)
    proj_b = ProjectRepository(session).get_or_create_by_name("项目乙", owner_id)

    specs = [
        # 标题, 状态, work_date, 优先级, 重点, 项目
        ("写周报", "todo", DAY_EARLY, "urgent", True, proj_a.id),
        ("修同步bug", "doing", DAY_MID, "normal", False, proj_a.id),
        ("等资料回传", "blocked", DAY_LATE, "low", False, proj_b.id),
        ("整理会议纪要", "done", DAY_MID, "normal", False, proj_a.id),
        ("随手记一笔", "note", DAY_LATE, "normal", False, None),
        ("陈年旧档案", "archived", DAY_OLDEST, "low", False, None),
    ]
    ids = {}
    for title, status, work_date, priority, is_key, project_id in specs:
        task = repo.create(
            owner_id,
            {
                "title": title,
                "status": status,
                "work_date": work_date,
                "priority": priority,
                "is_key": is_key,
                "project_id": project_id,
            },
        )
        ids[title] = task.id

    dead = repo.create(owner_id, {"title": "删掉的", "status": "todo", "work_date": DAY_LATE})
    repo.soft_delete(dead)
    ids["_deleted"] = dead.id
    return ids, {"a": proj_a.id, "b": proj_b.id}


def _count_sql(session, where_sql):
    """用一条独立手写的 SQL 数一遍，作为仓储的对照组（避免自证）。"""
    stmt = f"SELECT COUNT(*) FROM tasks WHERE deleted_at IS NULL AND {where_sql}"
    return session.execute(text(stmt)).scalar_one()


# (过滤参数, 期望命中数)——期望值是照着上面 specs 手数出来的
CASES = [
    pytest.param({}, 6, id="无过滤=全部可见行"),
    pytest.param({"status": "done"}, 1, id="status=done"),
    pytest.param({"status": "note"}, 1, id="status=note"),
    pytest.param({"open": True}, 3, id="open=未完结三态"),
    pytest.param({"exclude_status": "note,archived"}, 4, id="exclude_status=note,archived"),
    pytest.param({"exclude_status": ["archived"]}, 5, id="exclude_status=序列"),
    pytest.param({"include_note": False}, 5, id="include_note=False"),
    pytest.param({"priority": "urgent"}, 1, id="priority=urgent"),
    pytest.param({"project_id": "A"}, 3, id="project_id=甲"),
    pytest.param({"work_date": "2026-12-01"}, 2, id="work_date=等值(旧参数)"),
    pytest.param({"work_date_from": DAY_MID}, 4, id="work_date_from 含边界"),
    pytest.param({"work_date_to": DAY_EARLY}, 2, id="work_date_to 含边界"),
    pytest.param({"work_date_from": DAY_MID, "work_date_to": DAY_LATE}, 4, id="区间两端"),
    pytest.param(
        {"work_date_from": DAY_OLDEST, "work_date_to": DAY_LATE, "open": True}, 3, id="区间+open 复合"
    ),
    pytest.param({"keyword": "周报"}, 1, id="keyword 命中标题"),
    pytest.param({"keyword": "回传"}, 1, id="keyword 命中描述外的标题"),
    pytest.param({"only_key": True}, 1, id="only_key"),
    pytest.param({"status": "done", "open": True}, 0, id="status 与 open 互斥→空集"),
]


def _resolve(filters, projects):
    """把 `"A"/"B"` 这种占位的项目名换成真 id（每个用例的库都是新建的，id 只能跑当时拿）。"""
    return {k: (projects[v.lower()] if v in ("A", "B") else v) for k, v in filters.items()}


@pytest.mark.parametrize("filters,expected", CASES)
def test_total_follows_every_filter(db, owner_id, filters, expected):
    """每一个过滤条件下，`total`、返回条数、以及一条独立 SQL 数出来的必须三者相等。"""
    with session_scope() as s:
        _, projects = _seed(s, owner_id)
        args = _resolve(filters, projects)
        items, _cursor, total = TaskRepository(s).list_page(owner_id, size=50, **args)
        # 对照：把同一套谓词手写一遍，不用仓储的代码
        sql = ["1=1"]
        if "status" in args:
            sql.append(f"status = '{args['status']}'")
        if args.get("open"):
            sql.append("status IN ('todo','doing','blocked')")
        for name in _as_status_list(args.get("exclude_status")):
            sql.append(f"status != '{name}'")
        if filters.get("include_note") is False:
            sql.append("status != 'note'")
        if "priority" in args:
            sql.append(f"priority = '{args['priority']}'")
        if "project_id" in args:
            sql.append(f"project_id = {args['project_id']}")
        if "work_date" in args:
            sql.append(f"date(work_date) = '{args['work_date']}'")
        if "work_date_from" in args:
            sql.append(f"work_date >= '{args['work_date_from']}'")
        if "work_date_to" in args:
            sql.append(f"work_date <= '{args['work_date_to']}'")
        if "keyword" in args:
            sql.append(f"(title LIKE '%{args['keyword']}%' OR detail LIKE '%{args['keyword']}%')")
        if args.get("only_key"):
            sql.append("is_key = 1")
        assert total == _count_sql(s, " AND ".join(sql)), f"total 与手写 SQL 不一致：{filters}"

    assert total == expected, f"total={total} 期望={expected} 过滤={filters}"
    assert len(items) == expected, f"列表条数与 total 不一致：{filters}"


def test_tombstone_never_counted(db, owner_id):
    """软删行不进 total，也不出现在列表——它是墓碑，不是「一条看不见的待办」。"""
    with session_scope() as s:
        ids, _ = _seed(s, owner_id)
        items, _cursor, total = TaskRepository(s).list_page(owner_id, size=50)
    assert ids["_deleted"] not in [t.id for t in items]
    assert total == 6
    assert all(t.status in ("todo", "doing", "blocked", "done", "note", "archived") for t in items)


def test_cursor_and_size_do_not_shrink_total(db, owner_id):
    """翻页只影响 items/next_cursor，`total` 必须保持稳定。

    否则用户翻到第二页时「共 N 条」会当场缩水，前端也分不清是数据变了还是翻页了。
    """
    with session_scope() as s:
        _seed(s, owner_id)
        repo = TaskRepository(s)
        first, cursor, total_first = repo.list_page(owner_id, size=2)
        second, cursor2, total_second = repo.list_page(owner_id, size=2, cursor=cursor)
        third, _c3, total_third = repo.list_page(owner_id, size=2, cursor=cursor2)

    assert [len(x) for x in (first, second, third)] == [2, 2, 2]
    assert total_first == total_second == total_third == 6, "翻页过程中 total 漂移了"
    ids = [t.id for page in (first, second, third) for t in page]
    assert len(set(ids)) == 6, "分页出现重复/漏行，游标与过滤谓词没对齐"


def test_invalid_work_date_is_loud_not_silent(db, owner_id):
    """坏日期不能被打折成「不过滤」：那会把全库条数当成筛选结果报给用户。"""
    with session_scope() as s:
        _seed(s, owner_id)
        with pytest.raises(ValueError):
            TaskRepository(s).list_page(owner_id, work_date_from="2026-13-99")


def test_api_meta_total_matches_items_when_filtered(client, db, owner_id):
    """端到端一致性锚点（工作中心.md §八.2）：`meta.total` == 同谓词的全部命中数。

    用 `size=1` 逼出分页，再逐页累加——旧实现下 `meta.total` 会是 7（含墓碑外的全库），
    而 `open=true` 实际只有 3 条，卡片与明细页当场对不上。
    """
    with session_scope() as s:
        _seed(s, owner_id)

    resp = client.get(TASKS, params={"open": "true", "work_date_to": "2026-12-02", "size": 1})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["meta"]["total"] == 3, f"meta.total 仍是全库数：{body['meta']['total']}"

    seen, cursor = [], body["meta"].get("next_cursor")
    seen += [item["id"] for item in body["data"]]
    while cursor:
        page = client.get(
            TASKS,
            params={
                "open": "true",
                "work_date_to": "2026-12-02",
                "size": 1,
                "cursor": cursor,
            },
        ).json()
        seen += [item["id"] for item in page["data"]]
        assert page["meta"]["total"] == 3, "翻页后 total 变了"
        cursor = page["meta"].get("next_cursor")
    assert len(seen) == 3 == len(set(seen)), f"逐页累加与 total 不符：{seen}"


def test_api_rejects_malformed_date(client, db, owner_id):
    """非法日期由 FastAPI 挡成 422，不该落到仓储去抛 ValueError 变 500。"""
    resp = client.get(TASKS, params={"work_date_from": "not-a-date"})
    assert resp.status_code == 422, resp.status_code


# ══ TD-30：TaskOut 是任务出口的唯一定义（字段集不允许各写一份）══════════
def test_serialize_keys_match_taskout_exactly(client, db, owner_id):
    """TD-30 收口：`serialize()` 改走 `TaskOut.model_validate(...).model_dump()`。

    之前手写 dict 与 response_model 各维护一份字段清单：`outcome_flags` 写了但
    schema 没有 → 被静默过滤；`started_at` 反之 → 前端只能关计时入口。
    这条钉的是**键集恒等**：响应字段 == `TaskOut.model_fields`，多一个少一个都红。
    """
    from app.modules.work.schemas import TaskOut

    created = client.post(
        TASKS, json={"title": "键集靶子", "priority": "normal", "work_date": "2026-12-07"}
    )
    assert created.status_code == 201, created.text[:300]
    task_id = created.json()["data"]["id"]

    single = client.get(f"{TASKS}/{task_id}").json()["data"]
    listed = client.get(TASKS, params={"keyword": "键集靶子"}).json()["data"][0]
    expected = set(TaskOut.model_fields)
    assert set(single) == expected, f"单条出口漏字段：{expected - set(single)}"
    assert set(listed) == expected, f"列表出口漏字段：{expected - set(listed)}"


def test_serialize_emits_json_mode_dates(client, db, owner_id):
    """单一出口后日期由 `mode="json"` 序列化：work_date 是 `YYYY-MM-DD` 字符串。

    服务层 serialize 若把 date 对象直接透给响应，FastAPI 会兜底但 `/sync/push`
    等非 Pydantic 路径就拿不到一致形态——这里锁 HTTP 面的实际字符串。
    """
    created = client.post(
        TASKS, json={"title": "日期靶子", "priority": "normal", "work_date": "2026-12-07"}
    )
    assert created.status_code == 201, created.text[:300]
    data = created.json()["data"]
    assert data["work_date"] == "2026-12-07"
    assert data["tags"] == [], "None 必须在出口被兜成 []，否则前端 map 崩"
