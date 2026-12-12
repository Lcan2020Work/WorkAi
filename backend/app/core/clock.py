"""时间基准唯一入口（TD-26 / D-1）：UTC 存储 ↔ 本地日历日的换算。

约定（工作中心 §四.1 / §五.4）：
- 库里时间戳一律 UTC naive（ADR-011，见 models/base.now_utc）；
- 「今日 / 本周」按 Settings.local_timezone 的本地日历日；
- 日界查询用 UTC **半开区间** [day_start_utc, day_end_utc)，末端取「次日本地零点」
  而不是「起点 + 24h」——DST 日只有 23/25 小时（Asia/Shanghai 无 DST，两者等价，
  但口径必须写准，见 tests/test_clock.py 的 America/New_York 用例）；
- 禁止在 SQL 里用 CURRENT_DATE / func.now() 判「今天」：那是服务器时区，不是用户的。

第一个生产消费者是 M1 的 overview 服务；本模块先以单测锁死口径。
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import get_settings
from app.db.models.base import now_utc


@lru_cache(maxsize=8)
def _tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        # 不静默回退到 UTC：那会让「今日」悄悄错 8 小时，比直接报错难查得多
        raise RuntimeError(
            f"时区 {name!r} 解析失败。Windows 没有系统 IANA 时区库，"
            "请先 pip install -r requirements.txt（含 tzdata）；"
            "或把 LOCAL_TIMEZONE 改成时区库里存在的名字。"
        ) from exc


def local_tz() -> ZoneInfo:
    return _tz(get_settings().local_timezone)


def _as_utc(moment: datetime) -> datetime:
    """naive 视为 UTC（库内约定）；aware 则换算到 UTC。"""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _to_utc_naive(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def to_local_date(moment_utc: datetime) -> date:
    """UTC 时刻 → 本地日历日。例：2026-12-01T23:30Z 在 Asia/Shanghai 是 12-02。"""
    return _as_utc(moment_utc).astimezone(local_tz()).date()


def local_today(now: datetime | None = None) -> date:
    """「今天」= 本地日历日；now 可注入以便测试（缺省取真实 UTC 当前时刻）。"""
    return to_local_date(now if now is not None else now_utc())


def day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    """本地日 → UTC naive 半开区间 [start, end)，end 是**次日本地零点**。"""
    tz = local_tz()
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return _to_utc_naive(start), _to_utc_naive(end)


def week_start(day: date) -> date:
    """本周起点 = 周一（D-1：weekday() 口径，周日属上周末尾）。"""
    return day - timedelta(days=day.weekday())


def combine_local_utc(day: date, local_time: time) -> datetime:
    """本地日历日 + 本地时刻 → UTC naive（TD-37 重复规则平移的基准，ADR-011）。

    每期 occurrence 的本地时钟时刻保持恒定（夏令时地区也如此），
    与 day_bounds_utc 的「本地日界→UTC」同一个换算方向。
    """
    return _to_utc_naive(datetime.combine(day, local_time, tzinfo=local_tz()))


# ── 本地时钟 HH:MM（M4b-E）：个人偏好提醒时间与 /settings/notify 共用校验 ──
HHMM_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
_HHMM_RE = re.compile(HHMM_PATTERN)


def is_hhmm(value: object) -> bool:
    """value 是否为合法 HH:MM（00:00-23:59，本地时钟口径）。"""
    return isinstance(value, str) and bool(_HHMM_RE.fullmatch(value))
