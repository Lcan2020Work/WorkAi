"""M3-C 报告生成用例（知识库与度量 §五 / 工作中心.md §八.1）。

锁的口径：
- 数字只来自 tasks：复用 /overview 同款谓词（done_between / focus_between / open_until）；
- 复盘**摘录**注入：同周期有复盘 → markdown 带「复盘摘录」小节 + `has_review=true`；
  没有复盘也能出报告（`has_review=false`，供前端提示「去补复盘」）；
- day / week / month 三档周期展开（week=周一起、month=整月），anchor 可回放历史；
- 报告**不落库**：生成后 reviews 表零新增（报告是事实的即时视图）；
- 无 key → source=mock（与 /ai/* 同约定），测试环境不依赖外网。
"""

from datetime import timedelta

from app.core import clock
from app.db.engine import session_scope
from app.modules.work.task_repo import TaskRepository

REPORTS = "/api/v1/reports"
REVIEWS = "/api/v1/reviews"


def ok(resp, codes=(200, 201)):
    assert resp.status_code in codes, f"{resp.status_code}: {resp.text[:300]}"
    return resp.json()["data"]


def _seed_tasks(owner_id, today):
    """三条任务：今日完成 / 今日进行 / 三天后的待办（日报不得提前把它算进待办）。"""
    with session_scope() as session:
        tasks = TaskRepository(session)
        tasks.create(
            owner_id,
            {"title": "修好登录页", "status": "done", "work_date": today, "spent_min": 45},
        )
        tasks.create(
            owner_id,
            {"title": "写周报草稿", "status": "doing", "work_date": today, "spent_min": 15},
        )
        tasks.create(
            owner_id,
            {"title": "三天后的活", "status": "todo", "work_date": today + timedelta(days=3)},
        )


def test_report_day_mock_from_task_facts(client, owner_id):
    today = clock.local_today()
    _seed_tasks(owner_id, today)

    data = ok(client.post(f"{REPORTS}/generate", json={"kind": "day"}))
    assert data["source"] == "mock", "测试环境无模型 key，必须回落本地规则"
    assert data["period_start"] == data["period_end"] == today.isoformat()
    assert data["has_review"] is False

    md = data["markdown"]
    assert f"# 工作日报（{today.isoformat()}）" in md
    assert "修好登录页" in md, "已完成的任务必须进报告"
    assert "写周报草稿" in md, "进行中的任务必须进报告"
    assert "三天后的活" not in md, "日报的待办谓词是 work_date <= 今天，不许把未来任务算进来"
    assert "专注 1 小时 0 分钟" in md, "专注时长复用 focus_between（45+15）"


def test_report_week_embeds_review_excerpt(client, owner_id):
    today = clock.local_today()
    week_start = clock.week_start(today)
    week_end = week_start + timedelta(days=6)

    ok(
        client.post(
            REVIEWS,
            json={
                "kind": "weekly",
                "period_start": week_start.isoformat(),
                "period_end": week_end.isoformat(),
                "sections": {"done_right": "本周聚焦交付", "one_line": "稳步推进"},
            },
        )
    )

    data = ok(client.post(f"{REPORTS}/generate", json={"kind": "week"}))
    assert data["period_start"] == week_start.isoformat()
    assert data["period_end"] == week_end.isoformat(), "周一 ~ 周日由 period_of 展开"
    assert data["has_review"] is True

    md = data["markdown"]
    assert "## 四、复盘摘录" in md
    assert "本周聚焦交付" in md, "复盘四栏必须摘录进报告"
    assert "**一句话**：稳步推进" in md


def test_report_month_period_and_no_persistence(client, owner_id):
    today = clock.local_today()
    before = len(client.get(REVIEWS).json()["data"])

    data = ok(client.post(f"{REPORTS}/generate", json={"kind": "month"}))
    assert data["period_start"] == today.replace(day=1).isoformat()
    next_month = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    assert data["period_end"] == (next_month - timedelta(days=1)).isoformat()

    after = len(client.get(REVIEWS).json()["data"])
    assert after == before, "报告不落库：生成月报不许顺手造出月度复盘"


def test_report_anchor_replays_history(client, owner_id):
    data = ok(client.post(f"{REPORTS}/generate", json={"kind": "day", "anchor": "2026-12-01"}))
    assert data["period_start"] == "2026-12-01" and data["period_end"] == "2026-12-01"


def test_report_invalid_kind_rejected(client):
    resp = client.post(f"{REPORTS}/generate", json={"kind": "year"})
    assert resp.status_code == 422, "档位白名单 day/week/month 由 schema 锁死"