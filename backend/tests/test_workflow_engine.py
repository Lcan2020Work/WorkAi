"""TD-32：规则引擎迁 tasks 模型（`app/services/workflow.py` + tasks 路由挂载点）。

被守住的不变式：
  1. 五个触发词全部挂在新路由上：task_created / task_updated / status_changed /
     timer_stopped / focus_added；
  2. 动作走任务服务、与主操作同一事务：set_status / add_tag / add_subtask /
     create_task / notify 都能改变任务或提醒中心；
  3. `create_task` 不重入引擎（天然无递归）：一次命中只该多出一条跟进任务；
  4. 一条坏规则（如非法状态值）只记日志，不把用户的主写入打成 500；
  5. dry-run 用任务样本（不再依赖 legacy `/logs`），未命中/样本不存在语义不变；
  6. `last_run_at` 一律 UTC（迁自退役的 test_timer_utc，前端按 UTC 解析显示）。
"""

import sqlite3
from datetime import datetime, timezone

from app.db import repository as repo

API = "/api/v1"
RULES = f"{API}/workflow/rules"
TASKS = f"{API}/tasks"
EVENTS = f"{API}/workflow/events"


def _rule(client, trigger, actions, conditions=None, name="测试规则"):
    resp = client.post(
        RULES,
        json={
            "name": name,
            "trigger": trigger,
            "conditions": conditions or {},
            "actions": actions,
        },
    )
    assert resp.status_code == 201, resp.text[:500]
    return resp.json()["id"]


def _create_task(client, **fields):
    payload = {"title": "样本任务", **fields}
    resp = client.post(TASKS, json=payload)
    assert resp.status_code == 201, resp.text[:500]
    return resp.json()["data"]


def test_task_created_chain_mutates_task_and_creates_followup(client):
    _rule(
        client,
        "task_created",
        [
            {"kind": "set_status", "value": "doing"},
            {"kind": "add_tag", "value": "自动化"},
            {"kind": "add_subtask", "value": "复核"},
            {"kind": "create_task", "title": "跟进任务", "status": "todo"},
        ],
        conditions={"title_contains": "修复"},
        name="创建链规则",
    )

    task = _create_task(client, title="修复登录页")

    assert task["status"] == "doing"
    assert "自动化" in task["tags"]
    assert [s["title"] for s in task["subtasks"]] == ["复核"]

    listing = client.get(TASKS, params={"q": "跟进任务"}).json()["data"]
    assert len(listing) == 1, "create_task 没建出跟进任务，或引擎递归建了多条"

    events = client.get(EVENTS).json()
    assert len(events) == 4, f"四个动作应各记一条事件，实得 {len(events)}"
    assert any("创建新任务" in e["message"] for e in events)

    rules = {r["id"]: r for r in client.get(RULES).json()}
    rule = next(r for r in rules.values() if r["name"] == "创建链规则")
    assert rule["run_count"] == 1


def test_task_updated_and_status_changed_fire_in_order(client):
    _rule(
        client,
        "task_updated",
        [{"kind": "add_tag", "value": "改过"}],
        name="更新规则",
    )
    _rule(
        client,
        "status_changed",
        [{"kind": "set_priority", "value": "urgent"}],
        name="状态规则",
    )

    task = _create_task(client, title="状态流转样本")

    # 仅改标题：只触发 task_updated，status_changed 不应误报
    patched = client.patch(f"{TASKS}/{task['id']}", json={"title": "改了标题"}).json()["data"]
    assert "改过" in patched["tags"]
    assert patched["priority"] == "normal"

    patched = client.patch(f"{TASKS}/{task['id']}", json={"status": "doing"}).json()["data"]
    assert patched["priority"] == "urgent"

    events = client.get(EVENTS).json()
    assert sum(1 for e in events if e["rule_name"] == "状态规则") == 1
    # 第二次 PATCH 同时满足 task_updated（再来一条事件）
    assert sum(1 for e in events if e["rule_name"] == "更新规则") == 2


def test_timer_stopped_and_focus_added_mounts(client):
    _rule(
        client,
        "timer_stopped",
        [{"kind": "add_tag", "value": "计时完成"}],
        name="计时规则",
    )
    _rule(
        client,
        "focus_added",
        [{"kind": "set_status", "value": "doing"}],
        name="专注规则",
    )

    task = _create_task(client, title="计时样本")
    started = client.post(
        f"{TASKS}/{task['id']}/timer/start", json={"at": "2026-12-13T01:00:00"}
    )
    assert started.status_code == 200, started.text[:300]
    stopped = client.post(
        f"{TASKS}/{task['id']}/timer/stop", json={"at": "2026-12-13T01:10:00"}
    ).json()["data"]
    assert "计时完成" in stopped["tags"], "timer_stopped 挂载点没触发规则"

    focused = client.post(f"{TASKS}/{task['id']}/focus", params={"minutes": 30}).json()["data"]
    assert focused["status"] == "doing", "focus_added 挂载点没触发规则"


def test_dry_run_uses_task_sample(client):
    task = _create_task(client, title="试运行样本", status="doing")

    payload = {
        "rule": {
            "name": "试运行",
            "trigger": "task_created",
            "conditions": {"status": "doing"},
            "actions": [{"kind": "add_tag", "value": "x"}],
        },
        "task_id": task["id"],
    }
    resp = client.post(f"{API}/workflow/dry-run", json=payload)
    assert resp.status_code == 200, resp.text[:500]
    data = resp.json()
    assert data["matched"] is True
    assert data["sample_task_id"] == task["id"]
    assert data["sample_task_title"] == "试运行样本"
    assert any("添加标签" in text for text in data["actions"])

    payload["rule"]["conditions"] = {"status": "done"}
    miss = client.post(f"{API}/workflow/dry-run", json=payload).json()
    assert miss["matched"] is False and miss["reason"] == "条件未命中样本任务"

    payload["task_id"] = 999999
    assert client.post(f"{API}/workflow/dry-run", json=payload).status_code == 404


def test_bad_action_does_not_break_main_write(client):
    """策略校验挡不住历史脏数据（如非法状态值）时，坏动作只跳过，主写入照常成功。"""
    rule_id = repo.add_rule(
        "坏动作规则", "task_created", {}, [{"kind": "set_status", "value": "bogus"}]
    )

    resp = client.post(TASKS, json={"title": "坏规则样本"})
    assert resp.status_code == 201, resp.text[:500]
    assert resp.json()["data"]["status"] == "todo"

    rules = {r["id"]: r for r in client.get(RULES).json()}
    assert rules[rule_id]["run_count"] == 0, "动作全部失败却记了运行次数"


def test_rule_last_run_at_written_utc(client, db):
    """`last_run_at` 必须是 UTC 串（ADR-011）：写成本地时间会让前端显示快 8 小时。"""
    rule_id = _rule(client, "task_created", [{"kind": "add_tag", "value": "utc"}], name="UTC规则")
    before = datetime.now(timezone.utc).replace(microsecond=0)
    _create_task(client, title="UTC样本")
    after = datetime.now(timezone.utc)

    with sqlite3.connect(db) as conn:
        ran = conn.execute(
            "SELECT last_run_at FROM workflow_rules WHERE id = ?", (rule_id,)
        ).fetchone()[0]
    assert ran, "规则命中后没写 last_run_at"
    parsed = datetime.strptime(ran, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    assert before <= parsed <= after, "last_run_at 写成了本地时间（前端按 UTC 解析）"