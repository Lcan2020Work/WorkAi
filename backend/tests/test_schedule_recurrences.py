"""重复日程（TD-37）回归网：物化展开 / 单条语义 / 系列操作 / 幂等 / 作业 / 导出。

锁七件事：
  - daily 规则一次铺满 90 天窗口（today..today+90 含端点 = 91 行），
    occurrence 的本地时钟时刻与时长与规则一致（clock.combine_local_utc 口径）；
  - weekly 按 byweekday 匹配（0=周一与 date.weekday 同口径）、monthly 短月钳月末；
  - 单条完成/删除不被 topup 复活（存在即跳过，软删行也算存在）；
  - 改系列只重建未来 planned（done 行保留），删系列 future/all 两种范围；
  - 幂等键重放不重复建规则（无 client_uuid 列，靠 change_log 唯一约束预检）；
  - occurrence 行以 entity="event" 进 pull 变更流，recurrence 行也进流（前端 no-op 推进游标）；
  - 数据导出白名单含 recurrences（九表）。

窗口口径提醒：horizon_end = today + 90，物化含两端；断言都从这里推导，不写死绝对日期。
"""

import calendar
import uuid
from datetime import date, datetime, time, timedelta, timezone

from app.core import clock
from app.services import jobs
from app.services.transfer_service import export_payload

RECURRENCES = "/api/v1/recurrences"
EVENTS = "/api/v1/events"
CHANGES = "/api/v1/sync/changes"

HORIZON = 90  # 与 service._HORIZON_DAYS 对齐
DAILY_ROWS = HORIZON + 1  # 含 today 与 today+90 两端


def local_start(day: date, hour: int = 9, minute: int = 0) -> datetime:
    """本地日历日 + 本地时刻 → UTC naive（与规则物化同一换算）。"""
    return clock.combine_local_utc(day, time(hour, minute))


def mk_payload(day: date = None, **over) -> dict:
    day = day or clock.local_today()
    start = local_start(day)
    payload = {
        "title": "晨会",
        "freq": "daily",
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=30)).isoformat(),
    }
    payload.update(over)
    return payload


def mk_recurrence(client, **over) -> dict:
    resp = client.post(RECURRENCES, json=mk_payload(**over))
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


def list_events(client, d1: date, d2: date, limit: int = 500) -> list:
    resp = client.get(
        EVENTS,
        params={"date_from": d1.isoformat(), "date_to": d2.isoformat(), "limit": limit},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def local_clock_of(naive_iso: str) -> time:
    """naive UTC 串 → 本地时钟（断言「每期同一时刻」用）。"""
    moment = datetime.fromisoformat(naive_iso).replace(tzinfo=timezone.utc)
    return moment.astimezone(clock.local_tz()).time()


# ---------------- 物化展开 ----------------
def test_create_daily_materializes_full_horizon(client):
    rec = mk_recurrence(client)
    today = clock.local_today()
    items = list_events(client, today, today + timedelta(days=HORIZON))

    assert len(items) == DAILY_ROWS, f"窗口应铺满 {DAILY_ROWS} 行，实际 {len(items)}"
    assert all(e["recurrence_id"] == rec["id"] for e in items)
    dates = [date.fromisoformat(e["occurrence_date"]) for e in items]
    assert dates == [today + timedelta(days=i) for i in range(DAILY_ROWS)], "日期序列不连续"
    assert all(local_clock_of(e["start_at"]) == time(9, 0) for e in items), "每期本地时刻漂移"
    span = datetime.fromisoformat(items[0]["end_at"]) - datetime.fromisoformat(items[0]["start_at"])
    assert span == timedelta(minutes=30), "时长未平移（应保持 end-start 差值）"
    assert all(e["status"] == "planned" for e in items)


def test_weekly_byweekday_matches_selected_days(client):
    today = clock.local_today()
    first = (today.weekday() + 1) % 7
    second = (today.weekday() + 3) % 7
    mk_recurrence(client, freq="weekly", byweekday=f"{first},{second}")

    items = list_events(client, today, today + timedelta(days=HORIZON))
    picked = {first, second}
    assert items, "weekly 规则没有生成任何 occurrence"
    assert all(date.fromisoformat(e["occurrence_date"]).weekday() in picked for e in items)
    assert len(items) >= 20, f"91 天窗口 ≈ 26 个匹配日，实际 {len(items)}"


def test_monthly_clamps_short_month(client):
    mk_recurrence(client, freq="monthly", month_day=31)
    today = clock.local_today()
    items = list_events(client, today, today + timedelta(days=HORIZON))

    assert items, "monthly 规则没有生成任何 occurrence"
    for e in items:
        d = date.fromisoformat(e["occurrence_date"])
        expected = min(31, calendar.monthrange(d.year, d.month)[1])
        assert d.day == expected, f"{d} 未钳到月末（期望 {expected} 日）"


# ---------------- 单条语义（occurrence 就是普通事件行）----------------
def test_single_occurrence_delete_and_topup_do_not_resurrect(client):
    mk_recurrence(client)
    day2 = clock.local_today() + timedelta(days=1)
    day3 = clock.local_today() + timedelta(days=2)

    tomorrow_events = list_events(client, day2, day2)
    assert len(tomorrow_events) == 1
    patched = client.patch(f"{EVENTS}/{tomorrow_events[0]['id']}", json={"status": "done"})
    assert patched.status_code == 200, patched.text

    day3_events = list_events(client, day3, day3)
    removed = client.delete(f"{EVENTS}/{day3_events[0]['id']}")
    assert removed.status_code == 200, removed.text

    result = jobs.run("recurrence_topup", clock.local_today(), force=True)
    assert result["status"] == "done"
    assert result["occurrences_created"] == 0, "topup 复活了单条删除的 occurrence"

    kept = list_events(client, day2, day2)
    assert len(kept) == 1 and kept[0]["status"] == "done", "topup 覆盖了单条完成"
    assert list_events(client, day3, day3) == [], "单条删除被 topup 复活"


# ---------------- 系列操作 ----------------
def test_update_series_rebuilds_future_planned_keeps_done(client):
    rec = mk_recurrence(client)
    today = clock.local_today()
    tomorrow = today + timedelta(days=1)

    done_row = list_events(client, tomorrow, tomorrow)[0]
    client.patch(f"{EVENTS}/{done_row['id']}", json={"status": "done"})

    resp = client.patch(f"{RECURRENCES}/{rec['id']}", json={"title": "新晨会"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["title"] == "新晨会"

    items = list_events(client, today, today + timedelta(days=HORIZON))
    assert len(items) == DAILY_ROWS, "重建后行数不对（重复或丢失）"

    kept = [e for e in items if e["id"] == done_row["id"]]
    assert kept and kept[0]["status"] == "done" and kept[0]["title"] == "晨会", "改系列覆盖了已完成行"

    future_new = [
        e
        for e in items
        if e["status"] == "planned" and date.fromisoformat(e["occurrence_date"]) >= today
    ]
    assert future_new and all(e["title"] == "新晨会" for e in future_new), "未来 planned 未按新规则重建"


def test_delete_recurrence_future_keeps_history(client):
    rec = mk_recurrence(client)
    today = clock.local_today()
    tomorrow = today + timedelta(days=1)

    done_row = list_events(client, tomorrow, tomorrow)[0]
    client.patch(f"{EVENTS}/{done_row['id']}", json={"status": "done"})

    resp = client.delete(f"{RECURRENCES}/{rec['id']}")  # 默认 mode=future
    assert resp.status_code == 200, resp.text
    assert client.get(f"{RECURRENCES}/{rec['id']}").status_code == 404, "规则未软删"

    assert list_events(client, today, today) == [], "future 模式没取消今天起的 planned"
    kept = list_events(client, tomorrow, tomorrow)
    assert len(kept) == 1 and kept[0]["status"] == "done", "future 模式误删了历史完成行"


def test_delete_recurrence_all_removes_history(client):
    rec = mk_recurrence(client)
    today = clock.local_today()
    tomorrow = today + timedelta(days=1)

    done_row = list_events(client, tomorrow, tomorrow)[0]
    client.patch(f"{EVENTS}/{done_row['id']}", json={"status": "done"})

    resp = client.delete(f"{RECURRENCES}/{rec['id']}", params={"mode": "all"})
    assert resp.status_code == 200, resp.text
    assert list_events(client, today, today + timedelta(days=HORIZON)) == [], "all 模式残留 occurrence"


# ---------------- 校验错误码 ----------------
def test_validation_error_codes(client):
    today = clock.local_today()
    start = local_start(today)
    cases = [
        ({"title": "x", "start_at": start.isoformat()}, "RECURRENCE_FREQ_INVALID"),
        ({"title": "x", "freq": "daily"}, "RECURRENCE_START_REQUIRED"),
        ({"freq": "daily", "start_at": start.isoformat()}, "RECURRENCE_TITLE_REQUIRED"),
        (
            {"title": "x", "freq": "daily", "start_at": start.isoformat(), "interval": 0},
            "RECURRENCE_INTERVAL_INVALID",
        ),
        (
            {"title": "x", "freq": "weekly", "start_at": start.isoformat(), "byweekday": "7"},
            "RECURRENCE_WEEKDAY_INVALID",
        ),
        (
            {"title": "x", "freq": "monthly", "start_at": start.isoformat(), "month_day": 32},
            "RECURRENCE_MONTH_DAY_INVALID",
        ),
        (
            {
                "title": "x",
                "freq": "daily",
                "start_at": start.isoformat(),
                "until_date": (today - timedelta(days=1)).isoformat(),
            },
            "RECURRENCE_UNTIL_INVALID",
        ),
        (
            {
                "title": "x",
                "freq": "daily",
                "start_at": start.isoformat(),
                "end_at": (start - timedelta(minutes=5)).isoformat(),
            },
            "RECURRENCE_TIME_RANGE_INVALID",
        ),
    ]
    for payload, code in cases:
        resp = client.post(RECURRENCES, json=payload)
        assert resp.status_code == 422, f"{code} 场景状态码 {resp.status_code}: {resp.text}"
        assert resp.json()["error"]["code"] == code, f"{code} 场景错误码不符：{resp.text}"


# ---------------- 幂等与变更流 ----------------
def test_idempotency_key_replay_does_not_duplicate(client):
    key = str(uuid.uuid4())
    payload = mk_payload()
    first = client.post(RECURRENCES, json=payload, headers={"Idempotency-Key": key})
    assert first.status_code == 201, first.text
    replay = client.post(RECURRENCES, json=payload, headers={"Idempotency-Key": key})
    assert replay.status_code == 201, replay.text
    assert replay.json()["data"]["id"] == first.json()["data"]["id"], "同键重放建了第二条规则"

    listing = client.get(RECURRENCES).json()["data"]
    assert len(listing) == 1
    today = clock.local_today()
    assert len(list_events(client, today, today + timedelta(days=HORIZON))) == DAILY_ROWS


def test_occurrence_rows_enter_pull_stream(client):
    rec = mk_recurrence(client)
    changes = client.get(CHANGES, params={"since": 0, "limit": 2000}).json()["data"]["changes"]

    event_creates = [c for c in changes if c["entity_type"] == "event" and c["op"] == "create"]
    assert len(event_creates) == DAILY_ROWS, "物化行没全进变更流，pull 端会缺日程"
    assert all(c["patch"].get("recurrence_id") == rec["id"] for c in event_creates)
    # 规则行也进流（前端对未知实体 no-op 推进游标，不破坏 pull）
    assert any(c["entity_type"] == "recurrence" for c in changes)


# ---------------- 作业与导出 ----------------
def test_topup_job_is_idempotent(client):
    mk_recurrence(client)
    first = jobs.run("recurrence_topup", force=True)
    assert first["status"] == "done" and first["rules"] == 1
    assert first["occurrences_created"] == 0, "刚创建的规则窗口已铺满，topup 不该补行"
    again = jobs.run("recurrence_topup", force=True)
    assert again["occurrences_created"] == 0


def test_export_includes_recurrences(client):
    rec = mk_recurrence(client)
    tables = export_payload()["tables"]
    assert "recurrences" in tables, "导出白名单漏了 recurrences（TD-37 九表口径）"
    assert any(row["id"] == rec["id"] for row in tables["recurrences"])
    assert any(row.get("recurrence_id") == rec["id"] for row in tables["events"]), (
        "导出 events 未带 recurrence_id"
    )