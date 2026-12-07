"""/overview 首屏契约回归网（[工作中心.md §四 / §八](../../docs/30-PRODUCT/工作中心.md)）。

这里锁的是**数字**，不是排版——十轮 HUD 包装如果套在错的数据上，只会让错更好看。
分四层：

1. **口径**（§四.2～§四.7）：完成率分母、逾期欠账、日界归属、成果不派生；
2. **时区边界**（§八.3）：注入时钟，不依赖跑测试那台机器的日期；
3. **一致性锚点**（§八.2）：卡片数字必须等于同参数下明细接口的条数，跨接口对账；
4. **信封规则**（§三）：`available:false` 不出 `data` 键、单卡故障不拖垮整屏。

只有走真实 HTTP 的锚点用例按「机器今天」相对播种（见 `_seed_relative` 的理由）。
"""

import re
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text

from app.core import clock
from app.db.engine import get_engine, session_scope
from app.db.models import OUTCOME_KINDS, WORK_STATUSES, Task
from app.db.uow import UnitOfWork
from app.repositories.project_repo import ProjectRepository
from app.modules.work.task_repo import TaskRepository
from app.schemas.overview import M2_CARDS, OVERVIEW_CARDS
from app.modules.work import service as task_service
from app.services import overview_service
from app.services.overview_service import QUOTES_PATH, build_overview

OVERVIEW = "/api/v1/overview"
TASKS_URL = "/api/v1/tasks"
PROJECTS_URL = "/api/v1/projects"

# 基准：UTC 2026-12-03T01:30 → Asia/Shanghai 本地 12-03 09:30。
# 刻意选在「本地已经跨天、UTC 还在凌晨」的错位区：任何拿 UTC 日期当「今天」的实现
# 都会在这里翻车（TD-26 / TD-29 两类 bug 一次覆盖）。
NOW = datetime(2026, 12, 3, 1, 30, tzinfo=timezone.utc)
TODAY = date(2026, 12, 3)
WEEK_START = date(2026, 11, 30)  # 12-03 是周四，本自然周起点是 11-30 周一
REAL_NOW = datetime.now(timezone.utc)  # HTTP 路径不注入时钟，只能用真实「今天」

PROJ_A = "首屏项目"  # active
PROJ_B = "暂停项目"  # paused：证明卡片取的是 status=active 而不是「所有项目」
PROJ_C = "归档项目"  # archived


# ══ 播种 ════════════════════════════════════════════════════════════════
def _seed_fixed(session, owner_id):
    """一套能把六个口径漏洞各自踩中的固定种子（绝对值断言专用）。

    期望值（today=2026-12-03，UTC+8）：
    - todo_open: count 4（含 3 条逾期欠账），items 逾期置顶且 urgent 在前
    - done_today: count 1（`今日完成` 的 completed_at=12-02T19:05Z = 本地 12-03 03:05）
    - focus_min: 80 = 15 + 20(随笔) + 45，**继续含 note**
    - projects: count 1（只有 A 是 active）、total 5（排除 note）、done 2 → progress 0.4
    - week_rate: total 4 / done 2 → 0.5；上周 total 3 / done 1 → 1/3
    - outcomes: 全 0、flagged False（标题写着「周报」也不许被猜成成果）
    """
    repo = ProjectRepository(session)
    pa = repo.get_or_create_by_name(PROJ_A, owner_id)
    pb = repo.get_or_create_by_name(PROJ_B, owner_id)
    pc = repo.get_or_create_by_name(PROJ_C, owner_id)
    repo.patch(pb, {"status": "paused"})
    repo.patch(pc, {"status": "archived"})

    tasks = TaskRepository(session)
    specs = [
        # key, title, status, work_date, spent, project, priority, completed_at(UTC naive)
        ("overdue_urgent", "逾期的急事", "todo", date(2026, 11, 27), 30, pa.id, "urgent", None),
        ("today_doing", "今天在做", "doing", TODAY, 15, pa.id, "normal", None),
        (
            "week_done",
            "本周完成",
            "done",
            date(2026, 12, 1),
            60,
            pa.id,
            "normal",
            datetime(2026, 12, 1, 5, 0),
        ),
        ("note", "写周报的随笔", "note", TODAY, 20, pa.id, "low", None),
        ("today_done", "今日完成", "done", TODAY, 45, pa.id, "normal", datetime(2026, 12, 2, 19, 5)),
        (
            "last_week_done",
            "上周完成",
            "done",
            date(2026, 11, 24),
            25,
            pb.id,
            "normal",
            datetime(2026, 11, 24, 2, 0),
        ),
        ("yesterday_open", "昨天该交", "todo", date(2026, 12, 2), 0, pa.id, "important", None),
        ("blocked_old", "卡住的欠账", "blocked", date(2026, 11, 28), 0, None, "normal", None),
    ]
    ids = {}
    for key, title, status, work_date, spent, project_id, priority, stamp in specs:
        task = tasks.create(
            owner_id,
            {
                "title": title,
                "status": status,
                "work_date": work_date,
                "spent_min": spent,
                "project_id": project_id,
                "priority": priority,
            },
        )
        ids[key] = task.id
        if stamp is not None:
            # `create()` 对 done 行会填 `now_utc()`，而真实「现在」并不在 2026-12-03，
            # 必须显式改写才能把行钉在指定的本地日里。
            session.get(Task, task.id).completed_at = stamp

    # 墓碑行：证明软删没有漏进任何一张卡（spent 给大值，混进 focus_min 就会被发现）
    dead = tasks.create(
        owner_id,
        {
            "title": "删掉的",
            "status": "todo",
            "work_date": TODAY,
            "spent_min": 9900,
            "project_id": pa.id,
        },
    )
    tasks.soft_delete(dead)
    ids["_deleted"] = dead.id
    return ids, {"a": pa.id, "b": pb.id, "c": pc.id}


@pytest.fixture
def seeded(db, owner_id):
    with session_scope() as session:
        ids, projects = _seed_fixed(session, owner_id)
    return ids, projects, owner_id


def _seed_relative(owner_id):
    """按**真实今天**相对播种，供走 HTTP 的锚点用例用（断言只比关系，不比绝对值）。

    为什么不能复用固定种子：HTTP 路径里 `build_overview` 不注入时钟，「今天」就是跑
    测试这台机器的本地日。若把 2026-12-03 的数字写死进锚点用例，用例换个日子就红——
    那红的是测试，不是产品。
    """
    today = clock.local_today()
    week_start = clock.week_start(today)
    with session_scope() as session:
        project = ProjectRepository(session).get_or_create_by_name("锚点项目", owner_id)
        tasks = TaskRepository(session)
        for offset, status in ((-3, "todo"), (0, "doing"), (0, "blocked")):
            tasks.create(
                owner_id,
                {
                    "title": f"锚点{status}{offset}",
                    "status": status,
                    "work_date": today + timedelta(days=offset),
                    "project_id": project.id,
                    "spent_min": 10,
                },
            )
        tasks.create(
            owner_id,
            {
                "title": "锚点done",
                "status": "done",
                "work_date": week_start,
                "project_id": project.id,
                "spent_min": 5,
            },
        )
        tasks.create(
            owner_id,
            {  # note：两边都必须把它排除在分母外
                "title": "锚点note",
                "status": "note",
                "work_date": today,
                "project_id": project.id,
                "spent_min": 7,
            },
        )
    return today, week_start, project.id


def _build(owner_id, *, now=NOW, top_n=10):
    with UnitOfWork() as uow:
        return build_overview(uow, owner_id, now=now, top_n=top_n)


def _data(payload, card):
    envelope = payload.cards[card]
    assert envelope["available"] is True, f"{card} 卡不可用：{envelope}"
    return envelope["data"]


def _changelog_count(owner_id):
    with session_scope() as session:
        return int(
            session.execute(
                text("SELECT COUNT(*) FROM change_log WHERE owner_id = :o"), {"o": owner_id}
            ).scalar_one()
        )


def _last_update_patch(owner_id):
    with session_scope() as session:
        return (
            session.execute(
                text(
                    "SELECT patch FROM change_log WHERE owner_id = :o AND op = 'update'"
                    " ORDER BY id DESC LIMIT 1"
                ),
                {"o": owner_id},
            ).scalar_one_or_none()
            or {}
        )


# ══ 一、信封形态（§三 规则 1 / §八.4）═══════════════════════════════════
def test_response_carries_all_nine_cards(client, db, owner_id):
    """九张卡必须**全部在场**：M2 的三张也要占位（D-4，不渲染等于看不出规划）。"""
    resp = client.get(OVERVIEW)
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()
    assert set(body["data"]["cards"]) == set(OVERVIEW_CARDS), (
        "卡片集合缺项或多项 → 前端 Bento 会拿到 undefined"
    )
    assert body["data"]["meta"]["date"]
    assert body["data"]["meta"]["snapshot_cursor"] >= 0


def test_info_cards_are_live_since_m2(client, db, owner_id):
    """信息管理三卡自 M2-A 起接真（信息管理.md §四.9～§四.11）。

    M1 时它们是 `pending("M2")` 占位（available:false + reason）；表建好、装配接上后
    必须翻为 available:true 且形状符合契约。空库回**真实的 0**，不再是「没做」。
    """
    cards = client.get(OVERVIEW).json()["data"]["cards"]
    for name in M2_CARDS:
        card = cards[name]
        assert card["available"] is True, f"{name} 应自 M2-A 起可用：{card}"
        assert "reason" not in card, f"{name} 已接真，不该再带 pending 的 reason"
        assert isinstance(card["data"], dict), card

    inbox = cards["inbox"]["data"]
    assert inbox["count"] == 0 and inbox["items"] == []
    schedule = cards["schedule"]["data"]
    assert schedule["count"] == 0 and schedule["items"] == []
    capture = cards["capture"]["data"]
    assert capture["hotkey"] == "Ctrl+Shift+Space"
    assert capture["desktop_only"] is True
    assert "items" not in capture, "capture 卡只回入口元信息，不返回列表（§四.11）"


def test_available_cards_do_carry_data(client, db, owner_id):
    """反过来也要成立：可用卡的 `data` 必须是对象，空库也不例外（前端才有固定槽位）。"""
    cards = client.get(OVERVIEW).json()["data"]["cards"]
    for name in (*OVERVIEW_CARDS,):
        assert cards[name]["available"] is True, cards[name]
        assert isinstance(cards[name]["data"], dict) and cards[name]["data"]


# ══ 二、同源（§八.1）════════════════════════════════════════════════════
def test_overview_sql_touches_only_whitelisted_tables(db, owner_id):
    """整个快照的 SQL 只能落在白名单表（§八.1 同源红线；M2-A 起含信息域两表）。

    `change_log` 是唯一允许的例外——`meta.snapshot_cursor` 取 `MAX(change_log.id)`，
    那是快照的**元数据**（这些数字属于几点几分的世界），不是任何一张卡的数据源。
    `captures` / `events` 自 M2-A 起是 inbox / schedule 两卡的合法数据源。
    """
    with session_scope() as session:
        _seed_fixed(session, owner_id)

    statements = []

    def _capture(_conn, _cursor, sql, _params, _context, _executemany):
        statements.append(sql)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        payload = _build(owner_id)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert payload.meta.date == TODAY
    joined = "\n".join(statements).lower()
    assert joined, "一条 SQL 都没抓到，这个用例就成了假绿"
    assert "log_entries" not in joined, "/overview 又去打旧表了（§八.1 同源红线）"

    touched = set(re.findall(r"(?:from|join)\s+([a-z_][a-z0-9_]*)", joined))
    allowed = {"tasks", "projects", "captures", "events", "change_log", "sqlite_master"}
    assert touched <= allowed, f"越界的数据表：{sorted(touched - allowed)}"


# ══ 三、六卡口径（§四.2～§四.7）═════════════════════════════════════════
def test_todo_card_includes_overdue_backlog(seeded):
    """§四.2：欠账不能在新的一天「从世界上消失」。

    旧 `/logs?date=today` 是严格等号 → 本机库实测今日新增 0 条而逾期 4 条，
    首屏是一张空卡。
    """
    ids, _, owner_id = seeded
    data = _data(_build(owner_id), "todo_open")
    assert data["count"] == 4, "count 要把逾期欠账算进来"
    assert data["overdue_count"] == 3
    assert [t["title"] for t in data["items"]] == [
        "逾期的急事",
        "昨天该交",
        "卡住的欠账",
        "今天在做",
    ], "排序应为：逾期置顶 → 优先级 → 到期日"
    assert [t["overdue"] for t in data["items"]] == [True, True, True, False]
    assert data["items"][0]["id"] == ids["overdue_urgent"]


def test_todo_items_capped_but_count_is_not(seeded):
    """`top_n` 只截 items：角标必须是「共 4 条」而不是「本页 2 条」（§五.5 的教训）。"""
    _, _, owner_id = seeded
    data = _data(_build(owner_id, top_n=2), "todo_open")
    assert len(data["items"]) == 2
    assert data["count"] == 4, "count 被 LIMIT 污染 → 用户看不出还欠多少"


def test_done_card_and_focus(seeded):
    """§四.3：完成按 `completed_at` 落本地日，`focus_min` 继续含随笔。"""
    _, _, owner_id = seeded
    data = _data(_build(owner_id), "done_today")
    assert data["count"] == 1
    assert data["items"][0]["title"] == "今日完成"
    # 带 Z 的 UTC（本接口的时区约定，见 schemas/overview.py 头部）
    assert data["items"][0]["done_at"] == "2026-12-02T19:05:00Z"
    assert data["focus_min"] == 80, "15 + 20(随笔) + 45，随笔上花的时间是真发生过的"


def test_week_rate_excludes_note_from_denominator(seeded):
    """§八.6 验收：随笔不进完成率分母。"""
    _, _, owner_id = seeded
    data = _data(_build(owner_id), "week_rate")
    assert (data["done"], data["total"]) == (2, 4)
    assert data["rate"] == 0.5, "把「写周报的随笔」算进分母会得到 2/5=0.4（TD-27 同源）"
    assert data["week_start"] == "2026-11-30" and data["week_end"] == "2026-12-03"
    assert abs(data["prev_rate"] - 1 / 3) < 1e-9


def test_trend_points_sum_to_total(seeded):
    """§四.5 锚点：趋势图每日之和必须等于环图分母（防「两套 SQL 各算一套」）。"""
    _, _, owner_id = seeded
    data = _data(_build(owner_id), "week_rate")
    trend = data["trend"]
    assert [p["date"] for p in trend] == ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"]
    assert sum(p["total"] for p in trend) == data["total"]
    assert sum(p["done"] for p in trend) == data["done"]
    # 没有任何记录的 11-30 也要出现（补零），否则趋势图横轴会缺一天
    assert trend[0] == {"date": "2026-11-30", "total": 0, "done": 0}


def test_projects_card_scope_and_stats(seeded):
    """§四.4：卡片只取 active，`overdue_count` 由注入的 today 算出。"""
    _, projects, owner_id = seeded
    data = _data(_build(owner_id), "projects")
    assert data["count"] == 1, "paused / archived 都不该进「进行中项目」"
    item = data["items"][0]
    assert item["name"] == PROJ_A and item["id"] == projects["a"]
    assert (item["total"], item["done"], item["progress"]) == (5, 2, 0.4)
    assert item["overdue_count"] == 2
    assert item["spent_min"] == 170, "spent_min 统计全部可见行，含随笔那 20 分钟"
    assert item["openable"] is False, "Local Bridge 属 M2，字段存在 ≠ 功能可用"


def test_outcomes_are_not_guessed(seeded):
    """§四.6 / D-3：标题里带「周报」也不算成果，只认显式 `outcome_flags`。

    这条是「数据必须真实」的护栏：自动派生出来的数字会随同步扩散到其它端。
    """
    _, _, owner_id = seeded
    data = _data(_build(owner_id), "outcomes")
    assert set(data["counts"]) == set(OUTCOME_KINDS), "五个类型都要在，前端才有固定槽位"
    assert set(data["counts"].values()) == {0}
    assert data["flagged"] is False, "全 0 时要给引导标记，而不是五个光秃秃的 0"


def test_quote_is_stable_within_a_day(seeded):
    """§四.7：每日一条、同日幂等，且不入库（两次装配 index 相同）。"""
    _, _, owner_id = seeded
    first = _data(_build(owner_id), "quote")
    second = _data(_build(owner_id), "quote")
    assert first["index"] == second["index"] and first["text"] == second["text"]
    assert first["source"] == "static", "接 AI 生成属 P2，这里恒 static"
    assert 0 <= first["index"] < first["count"]
    assert first["count"] == len(overview_service._quotes())
    assert first["day"] == "2026-12-03"


def test_quote_items_carry_full_list_for_local_rotation(seeded):
    """TD-31 收口：「换一条」靠 `items` 本地轮换，只给 count 算得出序号、取不到文本。

    `items` 必须与文案库全量一致、与 `text/index` 自洽，前端才好直接
    `(index+1) % items.length`——离线也换得动，不新增按需接口。
    """
    _, _, owner_id = seeded
    data = _data(_build(owner_id), "quote")
    texts = overview_service._quotes()
    assert data["items"] == list(texts), "全量下发必须与文案库一致（含顺序）"
    assert data["items"][data["index"]] == data["text"], "index 指向的必须是当前展示句"
    assert len(data["items"]) == data["count"]


def test_quotes_file_has_no_duplicates():
    """文案库重复会让「手动换一条」在某几天看起来没反应（不同 index 撞同一句）。"""
    texts = overview_service._quotes()
    assert len(texts) >= 60, f"§四.7 要求 ≥60 条，当前 {len(texts)}"
    assert len(set(texts)) == len(texts), f"存在重复文案：{[t for t in texts if texts.count(t) > 1]}"
    assert all(texts), "空条目会让卡片渲染成一行空白"
    assert max(len(t) for t in texts) <= 60, "长句会把卡片撑破"
    assert QUOTES_PATH.exists()


# ══ 四、时区边界（§八.3）═════════════════════════════════════════════════
def test_local_early_morning_completion_belongs_to_today(db, owner_id):
    """注入 now=2026-12-01T23:30Z → 本地 12-02 07:30，必须算 12-02 的完成。

    文档钉死的验收用例。按 UTC 取日会把它归到 12-01，首屏「今日完成」少 1 条而
    明细页不少——两边对不上账（TD-26 的成因）。
    """
    with session_scope() as session:
        tasks = TaskRepository(session)
        early = tasks.create(
            owner_id,
            {
                "title": "凌晨做完的",
                "status": "done",
                "work_date": date(2026, 12, 2),
            },
        )
        session.get(Task, early.id).completed_at = datetime(2026, 12, 1, 23, 30)

    payload = _build(owner_id, now=datetime(2026, 12, 1, 23, 30, tzinfo=timezone.utc))
    assert payload.meta.date == date(2026, 12, 2), "meta.date 用了 UTC 日而不是本地日"
    data = _data(payload, "done_today")
    assert [t["title"] for t in data["items"]] == ["凌晨做完的"], "本地 00:00–08:00 的完成被归到了昨天"


def test_local_day_boundary_is_half_open(db, owner_id):
    """本地零点整属于**新的一天**：12-02T16:00Z = 本地 12-03 00:00，不能落在 12-02。

    日界若写成闭区间 `[start, start+24h]`，跨界那条会被相邻两天的快照各算一次
    ——重复计数比漏计数更难被发现。
    """
    with session_scope() as session:
        tasks = TaskRepository(session)
        edge = tasks.create(
            owner_id,
            {
                "title": "零点整做完的",
                "status": "done",
                "work_date": date(2026, 12, 3),
            },
        )
        session.get(Task, edge.id).completed_at = datetime(2026, 12, 2, 16, 0)

    prev_day = _build(owner_id, now=datetime(2026, 12, 2, 15, 59, tzinfo=timezone.utc))
    assert prev_day.meta.date == date(2026, 12, 2)
    assert _data(prev_day, "done_today")["count"] == 0, "闭区间把次日零点算进了今天"

    this_day = _build(owner_id, now=datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc))
    assert this_day.meta.date == date(2026, 12, 3)
    assert _data(this_day, "done_today")["count"] == 1


def test_rate_is_null_not_zero_when_no_denominator(db, owner_id):
    """§三 规则 3：分母 0 → `rate` 是 null（前端「—」），不是 0.0。

    周一早上没有任何记录时，「本周完成率 0%」是一个没根据的结论。
    """
    week = _data(_build(owner_id), "week_rate")
    assert week["total"] == 0 and week["rate"] is None, "null 与 0 语义不同，不能互换"
    assert week["prev_rate"] is None
    assert week["trend"][0]["total"] == 0
    # 「—」的前提是字段还在：被 `exclude_none` 抹掉的话前端只能猜
    assert "rate" in week and "prev_rate" in week


# ══ 五、三处一致性锚点（§八.2）══════════════════════════════════════════
def test_todo_card_matches_tasks_endpoint(client, db, owner_id):
    """锚点 1（§四.2）：卡片 count == `GET /tasks?open=true&work_date_to=today` 的 total。"""
    today, _, _ = _seed_relative(owner_id)
    card = _data(_build(owner_id, now=REAL_NOW), "todo_open")
    resp = client.get(TASKS_URL, params={"open": True, "work_date_to": today.isoformat()})
    assert resp.status_code == 200, resp.text[:300]
    assert resp.json()["meta"]["total"] == card["count"], (
        "明细页「共 N 条」与首屏角标不一致 → 用户认定数据错了（TD-25 同族）"
    )


def test_projects_card_matches_projects_endpoint(client, db, owner_id):
    """锚点 2（§四.4）：卡片项目数 == `GET /projects?status=active` 的条数。"""
    _seed_relative(owner_id)
    card = _data(_build(owner_id), "projects")
    resp = client.get(PROJECTS_URL, params={"status": "active"})
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()
    assert len(body["data"]) == card["count"] == body["meta"]["total"]
    # 项目页要进度环，所以默认带 stats（§四.4）
    assert body["data"][0]["stats"]["total"] >= 1


def test_week_rate_matches_tasks_endpoint(client, db, owner_id):
    """锚点 3（§四.5）：done/total == 明细页同参数（含 exclude_status）的 count。"""
    today, week_start, _ = _seed_relative(owner_id)
    week = _data(_build(owner_id, now=REAL_NOW), "week_rate")
    base = {
        "work_date_from": week_start.isoformat(),
        "work_date_to": today.isoformat(),
        "exclude_status": "note,archived",
    }

    total = client.get(TASKS_URL, params=base).json()["meta"]["total"]
    done = client.get(TASKS_URL, params={**base, "status": "done"}).json()["meta"]["total"]
    assert (done, total) == (week["done"], week["total"]), "环图与明细页各算一套 → 完成率成了不可核对的黑箱"


# ══ 六、单卡降级（§三 规则 2 / §五.2 SAVEPOINT）═════════════════════════
def test_one_broken_card_does_not_kill_the_screen(client, db, owner_id, monkeypatch):
    """一条 SQL 报错只降级那一格，其余卡照常可用（§三 规则 2）。

    另断一句真正有牙齿的：下发过 `SAVEPOINT`。为什么需要这条形式断言——已经探针实测：
    **SQLite 下语句报错不会 abort 事务**，所以把 `_build_safely` 退化成裸 `try/except`
    上面那些行为断言仍然是绿的（假绿）。会翻车的是 PostgreSQL（M5 要切）：语句报错
    会把事务置为 aborted，后续每张卡都 `InFailedSqlTransaction`。行为红不了，就只能
    钉结构。
    """

    def _boom(self, *_args, **_kwargs):
        self._session.execute(text("SELECT * FROM table_that_does_not_exist"))

    monkeypatch.setattr(TaskRepository, "open_until", _boom)

    statements = []

    def _capture(_conn, _cursor, sql, _params, _context, _executemany):
        statements.append(sql)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        resp = client.get(OVERVIEW)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert resp.status_code == 200, f"单卡故障不该外溢成 5xx：{resp.status_code}"
    cards = resp.json()["data"]["cards"]

    broken = cards["todo_open"]
    assert broken["available"] is False
    assert broken["error"]["code"] == "OVERVIEW_CARD_UNAVAILABLE"
    assert broken["error"]["details"]["card"] == "todo_open"
    assert "data" not in broken, "降级卡不得带 data（哪怕是空对象）"
    assert "count" not in broken["error"], "异常绝不能降级成数字 0（那是一个结论）"

    # 坏卡之后的卡必须还活着
    for name in ("done_today", "week_rate", "projects", "outcomes", "quote"):
        assert cards[name]["available"] is True, f"{name} 被上一张卡的失败拖垮了：{cards[name]}"

    issued = " ".join(statements).upper()
    assert "SAVEPOINT" in issued and "ROLLBACK TO SAVEPOINT" in issued, (
        "降级没走 SAVEPOINT：SQLite 下看不出来，切到 PG 就变成一张坏卡拖垮整屏"
    )


def test_quote_failure_degrades_independently(client, db, owner_id, monkeypatch):
    """文案库读不出来时也只降级那一格（quote 是六卡里唯一不碰数据库的）。"""

    def _boom():
        raise OSError("quotes.json 读不到")

    monkeypatch.setattr(overview_service, "_quotes", _boom)

    resp = client.get(OVERVIEW)
    assert resp.status_code == 200
    cards = resp.json()["data"]["cards"]
    assert cards["quote"]["available"] is False
    assert cards["todo_open"]["available"] is True, "非数据库卡失败不该污染事务"


# ══ 七、成果闭环（§八.5）与入参校验（§六）══════════════════════════════
def test_flagging_outcome_roundtrips_and_is_idempotent(client, db, owner_id):
    """打标 → change_log 有记录 → 卡片 +1 → 同 `Idempotency-Key` 重放 → 计数不变。

    §八.5 是 M1 唯一要求「写链路也通」的卡，所以这里全走 HTTP，不打桩。
    """
    today = clock.local_today()
    with session_scope() as session:
        task = TaskRepository(session).create(
            owner_id,
            {
                "title": "交付方案",
                "status": "done",
                "work_date": today,
            },
        )
        task_id = task.id

    def outcome_count():
        return _data(_build(owner_id, now=REAL_NOW), "outcomes")["counts"]["report"]

    assert outcome_count() == 0

    key = "op-overview-report-1"
    before = _changelog_count(owner_id)
    resp = client.patch(
        f"{TASKS_URL}/{task_id}",
        json={"outcome_flags": {"report": True}},
        headers={"Idempotency-Key": key},
    )
    assert resp.status_code == 200, resp.text[:300]
    assert resp.json()["data"]["outcome_flags"] == {"report": True}
    assert outcome_count() == 1, "打了标卡片不动 = 静默吞掉一次用户操作"

    after = _changelog_count(owner_id)
    assert after == before + 1, "写实体必须同事务写变更流（不变式 1）"
    assert "outcome_flags" in _last_update_patch(owner_id), "变更流里看不到这一列，多端就同步不过来"

    # 重放：同 key 带着不同的 body 再来一次，仍应命中幂等而不产生副作用
    replay = client.patch(
        f"{TASKS_URL}/{task_id}",
        json={"outcome_flags": {"report": True, "customer": True}},
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 200, replay.text[:300]
    assert _changelog_count(owner_id) == after, "幂等没兜住，重放又写了一条"
    assert outcome_count() == 1, "重放改写了计数"


def test_outcome_needs_no_done_status(client, db, owner_id):
    """成果口径只看 `work_date = today` 与显式标记，与 `status` 无关。

    「客户已确认」这类成果常常还挂在 doing 上。若将来有人给这张卡加「只数 done」，
    这条会红——那是 §四.6 的口径，不是笔误。
    """
    with session_scope() as session:
        TaskRepository(session).create(
            owner_id,
            {
                "title": "客户已确认",
                "status": "doing",
                "work_date": clock.local_today(),
                "outcome_flags": {"customer": True},
            },
        )
    data = _data(_build(owner_id, now=REAL_NOW), "outcomes")
    assert data["counts"]["customer"] == 1
    assert data["flagged"] is True


@pytest.mark.parametrize(
    "flags",
    [
        {"repotr": True},  # 键名打错一个字母 → 永远不计数
        {"report": "yes"},  # 值不是真假值
        {"report": 1.5},  # 浮点也不是真假值
    ],
)
def test_invalid_outcome_flags_rejected_by_api(client, db, owner_id, flags):
    """非法 `outcome_flags` 必须 422，而不是静默存下永不上屏的数据（§六）。"""
    with session_scope() as session:
        task = TaskRepository(session).create(
            owner_id,
            {
                "title": "校验靶子",
                "status": "todo",
                "work_date": clock.local_today(),
            },
        )
        task_id = task.id
    before = _changelog_count(owner_id)

    resp = client.patch(f"{TASKS_URL}/{task_id}", json={"outcome_flags": flags})
    assert resp.status_code == 422, resp.text[:300]
    assert resp.json()["error"]["code"] == "TASK_OUTCOME_KIND_INVALID"
    assert _changelog_count(owner_id) == before, "校验失败的写入不该留下变更流"


def test_invalid_outcome_flags_rejected_in_service(db, owner_id):
    """服务层也要挡：`/sync/push` 传的是原始 dict，没有 pydantic 兜底。"""
    with session_scope() as session:
        task = TaskRepository(session).create(
            owner_id,
            {
                "title": "同步靶子",
                "status": "todo",
                "work_date": clock.local_today(),
            },
        )
        task_id = task.id

    with UnitOfWork() as uow:
        with pytest.raises(Exception) as exc_info:
            task_service.update_from_raw(uow, owner_id, task_id, {"outcome_flags": "report"})
    assert exc_info.value.code == "TASK_OUTCOME_KIND_INVALID"


def test_projects_write_unlocked_in_m2(client, db, owner_id):
    """M2-A 起 projects 写接口已开（routers/projects.py 的三条解除理由已回写）。

    M1 时 POST 刻意 405：`sync/service` 对 `entity != "task"` 一律回
    SYNC_ENTITY_UNSUPPORTED，开写会造成「服务端记了变更流、客户端同步不过来」
    的半截协议面。M2-A 补上 `entity:'project'` 分发后，这条约束解除。
    """
    first = client.post(PROJECTS_URL, json={"name": "解锁的项目"})
    assert first.status_code == 201, first.text[:300]
    assert first.json()["data"]["name"] == "解锁的项目"

    dup = client.post(PROJECTS_URL, json={"name": "解锁的项目"})
    assert dup.status_code == 409, dup.text[:300]
    assert dup.json()["error"]["code"] == "PROJECT_NAME_DUPLICATED"

    missing = client.get(f"{PROJECTS_URL}/999999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "PROJECT_NOT_FOUND"


# ══ 八、status_counts（§四.8 / D-7，B2 新增顶层字段）══════════════════
def _status_data(payload):
    envelope = payload.status_counts
    assert envelope["available"] is True, f"status_counts 不可用：{envelope}"
    return envelope["data"]


def test_status_counts_is_top_level_not_tenth_card(client, db, owner_id):
    """D-7：`status_counts` 与 cards 平级，**不进九卡键集**（冒烟 len(cards)==9 不变）。"""
    body = client.get(OVERVIEW).json()["data"]
    assert set(body["cards"]) == set(OVERVIEW_CARDS)
    assert "status_counts" not in body["cards"], "做成第十张卡会破坏九卡叙事与冒烟断言"
    sc = body["status_counts"]
    assert sc["available"] is True
    for bucket in (sc["data"]["today"], sc["data"]["week"]):
        assert set(bucket["by_status"]) == set(WORK_STATUSES), "五键恒定，前端按固定键取值"
        assert bucket["total"] == sum(bucket["by_status"].values())


def test_status_counts_buckets(seeded):
    """§四.8 口径：today 不含欠账、week 含 note、focus 与 done_today 同口径。

    固定种子下：today = doing 1 + done 1 + note 1（focus 15+45+20=80）；
    week = 再加 yesterday_open(todo) 与 week_done(done)（focus 再加 60=140）。
    三条逾期欠账（11-27/11-28/12-02）不在 today 桶——它们归待办卡管。
    """
    _, _, owner_id = seeded
    payload = _build(owner_id)
    sc = _status_data(payload)
    assert sc["today"]["by_status"] == {"todo": 0, "doing": 1, "blocked": 0, "done": 1, "note": 1}
    assert sc["today"]["total"] == 3, "todo_open.count==4 含欠账，today 桶不含——两个数字不得混用"
    assert sc["today"]["focus_min"] == 80
    assert sc["today"]["focus_min"] == _data(payload, "done_today")["focus_min"], (
        "同屏两个「今日专注」必须相等（同一份 focus 谓词）"
    )
    assert sc["week"]["by_status"] == {"todo": 1, "doing": 1, "blocked": 0, "done": 2, "note": 1}
    assert sc["week"]["total"] == 5
    assert sc["week"]["focus_min"] == 140
    # week_rate 分母排 note（4）而分布含 note（5）：用途不同，差异是口径而不是 bug
    assert _data(payload, "week_rate")["total"] == 4


def test_status_counts_excludes_archived_but_focus_includes_it(seeded):
    """archived 不进分布（五键里没有它），但花掉的时间是真发生的 → focus 继续含。"""
    _, _, owner_id = seeded
    with session_scope() as session:
        TaskRepository(session).create(
            owner_id,
            {
                "title": "归档的",
                "status": "archived",
                "work_date": TODAY,
                "spent_min": 100,
            },
        )
    payload = _build(owner_id)
    sc = _status_data(payload)
    assert sc["today"]["total"] == 3, "archived 混进了分布"
    assert "archived" not in sc["today"]["by_status"]
    assert sc["today"]["focus_min"] == 180, "80 + 100，与 focus_on 不带状态过滤同口径"
    assert sc["today"]["focus_min"] == _data(payload, "done_today")["focus_min"]


def test_status_counts_empty_db_is_correct_zero(db, owner_id):
    """空库的 0 是**正确的 0**（字段在、链路通），五键仍须齐全。"""
    sc = _status_data(_build(owner_id))
    for bucket in (sc["today"], sc["week"]):
        assert bucket["by_status"] == {s: 0 for s in WORK_STATUSES}
        assert bucket["total"] == 0 and bucket["focus_min"] == 0


def test_status_counts_matches_tasks_endpoint(client, db, owner_id):
    """锚点 5（§四.8）：五态各对 `GET /tasks?status=X&work_date=today` 的 meta.total；
    total 对 `exclude_status=archived`；focus 对 done_today 卡。跨接口对账，不靠人记。"""
    today, _, _ = _seed_relative(owner_id)
    payload = _build(owner_id, now=REAL_NOW)
    sc = _status_data(payload)
    for status in WORK_STATUSES:
        resp = client.get(TASKS_URL, params={"status": status, "work_date": today.isoformat()})
        assert resp.status_code == 200, resp.text[:300]
        assert resp.json()["meta"]["total"] == sc["today"]["by_status"][status], (
            f"{status} 分布与明细页不一致（TD-25 同族）"
        )
    resp = client.get(TASKS_URL, params={"work_date": today.isoformat(), "exclude_status": "archived"})
    assert resp.json()["meta"]["total"] == sc["today"]["total"]
    assert sc["today"]["focus_min"] == _data(payload, "done_today")["focus_min"]


def test_status_counts_degrades_independently(client, db, owner_id, monkeypatch):
    """它坏了只降级这一个字段，九卡不受影响（信封三规则对顶层字段同样适用）。"""

    def _boom(self, *_args, **_kwargs):
        self._session.execute(text("SELECT * FROM table_that_does_not_exist"))

    monkeypatch.setattr(TaskRepository, "status_distribution", _boom)
    resp = client.get(OVERVIEW)
    assert resp.status_code == 200
    body = resp.json()["data"]
    sc = body["status_counts"]
    assert sc["available"] is False
    assert sc["error"]["code"] == "OVERVIEW_CARD_UNAVAILABLE"
    assert sc["error"]["details"]["card"] == "status_counts"
    assert "data" not in sc, "降级不得带 data，更不得降级成数字 0"
    for name in ("todo_open", "done_today", "week_rate", "projects", "outcomes", "quote"):
        assert body["cards"][name]["available"] is True, f"{name} 被 status_counts 的失败拖垮了"
