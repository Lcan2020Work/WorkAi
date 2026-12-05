"""时间基准口径（TD-26 / D-1）：这些算例就是「今日/本周」的定义本身。

锁死三件事：
1. UTC 深夜 = 本地次日（工作中心 §八.3 的注入算例 2026-12-01T23:30Z → 12-02）；
2. 日界末端是「次日本地零点」而非「+24h」——用 America/New_York 的 DST 日证明
   （Asia/Shanghai 无 DST，两种写法等价，但口径必须按前者实现）；
3. 时区解析失败必须炸出可行动的报错，绝不静默回退 UTC。
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.clock import day_bounds_utc, local_today, to_local_date, week_start
from app.core.config import get_settings

# 工作中心 §八.3 的标准算例：UTC 12-01 23:30 = 上海 12-02 07:30
UTC_MOMENT = datetime(2026, 12, 1, 23, 30)


@pytest.fixture
def set_tz(monkeypatch):
    """改 LOCAL_TIMEZONE 并让 Settings 缓存失效；teardown 再清一次，
    否则改过的时区会漏给下一个用例（get_settings 是 lru_cache）。"""

    def _set(name: str):
        monkeypatch.setenv("LOCAL_TIMEZONE", name)
        get_settings.cache_clear()

    yield _set
    get_settings.cache_clear()


def test_utc_late_night_is_local_tomorrow(set_tz):
    set_tz("Asia/Shanghai")
    assert to_local_date(UTC_MOMENT) == date(2026, 12, 2)


def test_utc_morning_stays_same_local_day(set_tz):
    set_tz("Asia/Shanghai")
    assert to_local_date(datetime(2026, 12, 1, 8, 0)) == date(2026, 12, 1)


def test_local_today_accepts_injected_now(set_tz):
    set_tz("Asia/Shanghai")
    assert local_today(UTC_MOMENT) == date(2026, 12, 2)


def test_aware_input_is_normalized_to_utc(set_tz):
    set_tz("Asia/Shanghai")
    aware = UTC_MOMENT.replace(tzinfo=timezone.utc)
    assert to_local_date(aware) == date(2026, 12, 2)


def test_day_bounds_shanghai(set_tz):
    set_tz("Asia/Shanghai")
    start, end = day_bounds_utc(date(2026, 12, 2))
    # 本地 12-02 零点 = UTC 12-01 16:00；返回必须是 naive（库内约定 UTC naive）
    assert (start, end) == (datetime(2026, 12, 1, 16, 0), datetime(2026, 12, 2, 16, 0))
    assert start.tzinfo is None and end.tzinfo is None


def test_dst_spring_forward_day_is_23_hours(set_tz):
    set_tz("America/New_York")
    start, end = day_bounds_utc(date(2026, 3, 8))  # 春季拨快日
    assert end - start == timedelta(hours=23), "「+24h」写法在 DST 日会切错日界"


def test_dst_fall_back_day_is_25_hours(set_tz):
    set_tz("America/New_York")
    start, end = day_bounds_utc(date(2026, 11, 1))  # 秋季拨慢日
    assert end - start == timedelta(hours=25)


def test_unknown_timezone_raises_actionable_error(set_tz):
    set_tz("Mars/Olympus")
    with pytest.raises(RuntimeError, match="tzdata"):
        to_local_date(UTC_MOMENT)


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2026, 12, 2), date(2026, 11, 30)),  # 周三 → 本周一
        (date(2026, 11, 30), date(2026, 11, 30)),  # 周一 → 自身
        (date(2026, 12, 6), date(2026, 11, 30)),  # 周日 → 上周一（周日属上周末尾）
    ],
)
def test_week_start_is_monday(day, expected):
    assert week_start(day) == expected
