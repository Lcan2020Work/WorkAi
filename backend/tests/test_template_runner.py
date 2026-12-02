"""TD-28：模板物化不能再挂在只读接口上（`app/services/template_runner.py`）。

被守住的不变式（按重要性排序）：
  1. **GET 无副作用**：`/stats/today` 连续调用不得改动画布。旧实现每次调用都跑
     `ensure_template_instances()`，而桌面精灵 60 秒轮询一次该接口
     （`frontend/src/pet/PetApp.vue` L116），一天最多 1440 次写尝试；真建出任务后还会
     经双写桥产出 `tasks` + `change_log`，等于把「刷首屏」变成同步流量源。
  2. **功能没被摘丢**：开机（lifespan）与显式 `POST /templates/run` 仍会把今天的重复
     任务生出来——TD-28 只换触发点，不是删功能。
  3. **同一天不重复建**：日期桩 + 底层按 `(source_template_id, date)` 幂等，双保险。
  4. **物化失败不拖垮启动，也不拖垮读接口**：启动路径的异常只记日志（与双写桥
     自愈同一套取舍）；旧写法把写挂在 GET 上，物化一报错首屏直接 500。
  5. **失败时不留假桩**：抛异常不能把「今天已跑过」写进内存，否则一次瞬时故障就永久
     吞掉当天的重复任务。

库文件来自 conftest 的 `db` fixture（每用例一个全新临时 SQLite，含旧表 + 新表），
不碰 `backend/data/worklog_data.db`；需要跑 lifespan 的用例再叠 `client`。
"""
import asyncio
import sqlite3
from contextlib import suppress

import pytest

from app.core.config import get_settings
from app.db import repository as repo
from app.services import template_runner

TITLE = "每日站会（TD-28 用例）"
API = "/api/v1"


def _query(sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _fingerprint() -> dict:
    """四张关键表的行数 + 同步游标，用来证明「这次调用没碰数据库」。"""
    return {
        "logs": _query("SELECT COUNT(*) FROM log_entries")[0][0],
        "tasks": _query("SELECT COUNT(*) FROM tasks")[0][0],
        "changes": _query("SELECT COUNT(*) FROM change_log")[0][0],
        "cursor": _query("SELECT COALESCE(MAX(id), 0) FROM change_log")[0][0],
    }


def _instances(template_id: int) -> list[int]:
    return [r[0] for r in _query(
        "SELECT id FROM log_entries WHERE source_template_id = ?", (template_id,)
    )]


def _bridged_tasks(template_id: int) -> list[int]:
    """双写桥是否跟着生成了 `tasks`（`source_ref` 存模板 id，见 log_bridge L110）。"""
    return [r[0] for r in _query("SELECT id FROM tasks WHERE source_ref = ?", (str(template_id),))]


def _boot():
    """重新跑一遍 lifespan 的客户端（启动钩子只在 `with` 进入时执行）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


@pytest.fixture
def daily_template(db):
    """一条启用中的每日模板，用例结束连它生成的实例（含桥里的 task）一起清掉。"""
    template_id = repo.add_template(TITLE, "daily", log_type="todo", priority="normal")
    template_runner.reset_state()  # 启动钩子已把当日桩打上，不清就看不见物化发生
    yield template_id
    for log_id in _instances(template_id):
        repo.delete_log(log_id)
    repo.delete_template(template_id)
    template_runner.reset_state()


# ── 1. GET 必须只读（TD-28 的正身）────────────────────────────────
def test_stats_today_is_read_only(client, daily_template):
    before = _fingerprint()

    for _ in range(3):  # 精灵一天要这样打 1440 次
        assert client.get(f"{API}/stats/today").status_code == 200

    assert _fingerprint() == before, "GET /stats/today 仍在写库（TD-28 未摘干净）"
    assert _instances(daily_template) == [], "只读接口不该生成模板任务"


def test_stats_family_stays_read_only(client, daily_template):
    """整组统计接口都得纯读，顺带钉住 `/stats/week`，防后来人再往 GET 上挂副作用。"""
    before = _fingerprint()

    for path in ("/stats/week", "/stats/today", "/health"):
        assert client.get(f"{API}{path}").status_code == 200

    assert _fingerprint() == before


# ── 2. 显式写入口仍可用（功能没被摘丢）────────────────────────────
def test_post_templates_run_materializes(client, daily_template):
    resp = client.post(f"{API}/templates/run")

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"created": 1}
    assert len(_instances(daily_template)) == 1
    assert len(_bridged_tasks(daily_template)) == 1, "新路径漏了双写桥"


# ── 3. 启动钩子 ─────────────────────────────────────────────────
def test_startup_hook_materializes_today(db, daily_template):
    """开机就该有今天的重复任务：用户不必先进设置页点「立即生成」。

    这里刻意不用 `client` fixture——它的 lifespan 跑在种子模板之前，要验启动钩子
    必须重新起一个 TestClient 再跑一遍 lifespan。
    """
    assert _instances(daily_template) == []  # 建模板本身不会生成实例
    template_runner.reset_state()

    with _boot() as c:
        assert c.get(f"{API}/health").status_code == 200

    assert len(_instances(daily_template)) == 1, "启动钩子没有物化今日模板任务"
    assert len(_bridged_tasks(daily_template)) == 1, "启动路径上的双写桥没跟进 tasks"


def test_two_restarts_on_same_day_keep_one_instance(db, daily_template):
    """重启不能把今天的任务建两遍（日期桩 + 底层幂等）。"""
    template_runner.reset_state()
    with _boot():
        pass
    template_runner.reset_state()
    with _boot():
        pass

    assert len(_instances(daily_template)) == 1


def test_guard_skips_same_day_but_force_recreates(client, daily_template):
    assert template_runner.run_today() == 1
    log_id = _instances(daily_template)[0]
    repo.delete_log(log_id)  # 用户手抖删掉今天这条；还原旧备份也是同样的局面

    assert template_runner.run_today() == 0, "当日桩没生效，同一天又跑了一遍"
    assert _instances(daily_template) == []

    assert template_runner.run_today(force=True) == 1, "显式入口应无视当日桩重新补齐"
    assert len(_instances(daily_template)) == 1


def test_force_run_never_duplicates(client, daily_template):
    assert template_runner.run_today(force=True) == 1
    assert template_runner.run_today(force=True) == 0, "底层按日期幂等，强制也不该建两条"
    assert len(_instances(daily_template)) == 1


# ── 4. 失败路径 ─────────────────────────────────────────────────
def test_materialize_failure_never_breaks_service(db, daily_template, monkeypatch):
    """物化坏了，服务不能坏：启动要能起来，只读接口也不能跟着 500。

    旧实现里这两个断言都是假的——写挂在 `GET /stats/today` 上，`ensure_template_instances()`
    一抛异常就直接把首屏打成 500（退回旧写法时本用例就是这么红的）。
    """
    def boom() -> int:
        raise RuntimeError("模拟模板物化炸库")

    monkeypatch.setattr(repo, "ensure_template_instances", boom)
    template_runner.reset_state()

    with _boot() as c:  # 启动钩子炸了也得把服务带起来
        assert c.get(f"{API}/health").status_code == 200
        assert c.get(f"{API}/stats/today").status_code == 200

    assert _instances(daily_template) == []  # 只是没生成，不是留下了半条脏数据


def test_failure_leaves_no_stale_guard(db, monkeypatch):
    """抛异常时不能把「今天已跑过」写进内存，否则当天的任务被永久吞掉。"""

    def boom() -> int:
        raise RuntimeError("瞬时故障")

    monkeypatch.setattr(repo, "ensure_template_instances", boom)
    template_runner.reset_state()
    with pytest.raises(RuntimeError):
        template_runner.run_today()

    assert template_runner._last_materialized is None, "失败却记了当日桩，今天再也不会重试"

    monkeypatch.setattr(repo, "ensure_template_instances", lambda: 7)
    assert template_runner.run_today() == 7  # 下一个触发点仍能补上


def test_keeper_ticks_and_survives_failures(monkeypatch):
    """跨日兜底：循环不能因一次异常就静默退出，否则长期不重启的机器又停在某天。"""
    calls: list[int] = []

    def fake_run() -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("模拟一次失败")
        return 0

    monkeypatch.setattr(template_runner, "run_today", fake_run)

    async def scenario() -> None:
        task = asyncio.create_task(template_runner.keeper(interval=0))
        await asyncio.sleep(0.05)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert len(calls) >= 2, "兜底协程第一次失败就退出了"
