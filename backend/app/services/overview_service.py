"""首屏聚合服务：一个只读事务出一个快照，逐卡装配（工作中心.md §三 / §五）。

为什么是「一个接口 + 单事务」而不是 N 个接口：需求 4 要求总览是默认首屏，逐卡请求
= 首屏 10+ 个并发请求，且各请求跨越的写入时点不同，卡片之间**天然对不上账**。
一致性由构造保证（同一事务的同一份数据），不靠前端对齐。

本模块只装配、不写 SQL：所有数字都来自各域仓储（§八.1 要求 /overview 只打
的任务/项目/信息域表，log_entries 一条都不许碰）。
"""

import json
import logging
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from app.core import clock
from app.core.config import get_settings
from app.db.models import OUTCOME_KINDS
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.info import service as info_service
from app.schemas.overview import (
    CaptureCard,
    DoneCard,
    DoneItem,
    InboxCard,
    InboxItem,
    OutcomeItem,
    OutcomesCard,
    OverviewMeta,
    OverviewPayload,
    ProjectItem,
    ProjectsCard,
    QuoteCard,
    ScheduleCard,
    ScheduleItem,
    StatusBucket,
    StatusCountsCard,
    TodoCard,
    TodoItem,
    TrendPoint,
    WeekRateCard,
    available,
    degraded,
)

logger = logging.getLogger("workai.overview")

QUOTES_PATH = Path(__file__).resolve().parents[1] / "resources" / "quotes.json"


@lru_cache(maxsize=1)
def _quotes() -> tuple:
    """内置文案库（§四.7）。坏文件宁可抛错让这张卡降级，也不要静默变成空卡。"""
    with QUOTES_PATH.open(encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"文案库为空或格式不对：{QUOTES_PATH}")
    texts = [str(item).strip() for item in raw]
    if any(not text for text in texts):
        raise RuntimeError(f"文案库存在空条目：{QUOTES_PATH}")
    return tuple(texts)


def _project_name(task) -> Optional[str]:
    return task.project.name if task.project else None


def _done_at(task) -> Any:
    """契约取 COALESCE(completed_at, updated_at)（D-2），与仓储里的过滤口径保持一致。"""
    return task.completed_at or task.updated_at


def _utc(moment: Any) -> Optional[str]:
    """库里存的 naive UTC → 带 `Z` 的字符串（见 schemas/overview.py 的时区约定段）。

    不直接让 pydantic 序列化 naive datetime：那会给出无时区标记的串，而
    `new Date("2026-12-03T01:52:47")` 在浏览器里是按**本地**解析的——同一个值会被
    算成晚 8 小时，正是 TD-29 在旧接口上修掉的那类错。标记补在值里，调用方想错都难。
    """
    return f"{moment.isoformat()}Z" if moment else None


# ── 逐卡装配 ────────────────────────────────────────────────────────────
def _card_todo(uow: UnitOfWork, owner_id: Optional[int], today, top_n: int) -> TodoCard:
    count, overdue_count, tasks = uow.tasks.open_until(owner_id, today, limit=top_n)
    items = [
        TodoItem(
            id=t.id,
            title=t.title,
            status=t.status,
            priority=t.priority,
            due_date=t.due_date,
            project=_project_name(t),
            spent_min=int(t.spent_min or 0),
            is_key=bool(t.is_key),
            overdue=t.work_date < today,  # 前端红标
            version=t.version,
        )
        for t in tasks
    ]
    return TodoCard(count=count, overdue_count=overdue_count, items=items)


def _card_done(uow: UnitOfWork, owner_id: Optional[int], today, top_n: int) -> DoneCard:
    start_utc, end_utc = clock.day_bounds_utc(today)
    count, tasks = uow.tasks.done_between(owner_id, start_utc, end_utc, limit=top_n)
    items = [
        DoneItem(
            id=t.id,
            title=t.title,
            project=_project_name(t),
            done_at=_utc(_done_at(t)),
            spent_min=int(t.spent_min or 0),
        )
        for t in tasks
    ]
    return DoneCard(count=count, items=items, focus_min=uow.tasks.focus_on(owner_id, today))


def _card_projects(uow: UnitOfWork, owner_id: Optional[int], today) -> ProjectsCard:
    projects = uow.projects.list(owner_id, status="active", recent_first=True)
    items = []
    for p in projects:
        stats = uow.projects.stats(p.id, owner_id, today=today)
        items.append(
            ProjectItem(
                id=p.id,
                name=p.name,
                status=p.status,
                color=p.color,
                total=stats["total"],
                done=stats["done"],
                doing=stats["doing"],
                blocked=stats["blocked"],
                spent_min=stats["spent_min"],
                progress=stats["progress"],
                overdue_count=stats["overdue_count"],
                openable=False,  # Local Bridge 属 M2，字段存在 ≠ 功能可用
            )
        )
    return ProjectsCard(count=len(items), items=items)


def _card_week(uow: UnitOfWork, owner_id: Optional[int], today) -> WeekRateCard:
    """本周完成率（§四.5）。

    `total` / `done` 由 trend **累加得出**，而不是另写一条聚合查询：这样
    「trend 每日值之和必须等于 total」（§八.5）由构造成立，不会出现
    「趋势图与环图各算一套」——旧周视图正是这么长歪的。
    """
    week_start = clock.week_start(today)
    by_day = {
        day: (total, done) for day, total, done in uow.tasks.daily_progress(owner_id, week_start, today)
    }

    trend = []
    total = done = 0
    cursor_day = week_start
    while cursor_day <= today:
        day_total, day_done = by_day.get(cursor_day, (0, 0))
        total += day_total
        done += day_done
        trend.append(TrendPoint(date=cursor_day, total=day_total, done=day_done))
        cursor_day += timedelta(days=1)

    prev_end = week_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)
    prev_total = prev_done = 0
    for _, day_total, day_done in uow.tasks.daily_progress(owner_id, prev_start, prev_end):
        prev_total += day_total
        prev_done += day_done

    return WeekRateCard(
        # 分母 0 → None（前端「—」）而不是 0.0：周一早上还没有任何记录时，
        # 「本周完成率 0%」是一个没根据的结论
        rate=(done / total) if total else None,
        done=done,
        total=total,
        week_start=week_start,
        week_end=today,
        prev_rate=(prev_done / prev_total) if prev_total else None,
        trend=trend,
    )


def _card_outcomes(uow: UnitOfWork, owner_id: Optional[int], today) -> OutcomesCard:
    """今日成果骨架（§四.6）：只投影 `outcome_flags`，**不做任何自动派生**。

    不猜关键词、不从 source 推断、不从 workflow_events 映射（D-3）。所以交付时
    这张卡几乎必然全 0——那是**正确的 0**：字段在、链路通、用户一打标就动。
    `flagged:false` 让前端显示引导文案，而不是光秃秃五个 0。
    """
    counts, by_kind = uow.tasks.outcome_projection(owner_id, today, OUTCOME_KINDS)
    items = {
        kind: [OutcomeItem(id=t.id, title=t.title, kind=kind, completed_at=_utc(_done_at(t))) for t in tasks]
        for kind, tasks in by_kind.items()
    }
    return OutcomesCard(counts=counts, items=items, flagged=any(counts.values()))


def _card_quote(today) -> QuoteCard:
    """每日一条、同日幂等（§四.7）：`index = toordinal() % len`，服务端算、不入库。"""
    texts = _quotes()
    index = today.toordinal() % len(texts)
    return QuoteCard(
        text=texts[index],
        day=today,
        source="static",
        index=index,
        # 前端「手动换一条」是本地 (index+1) % count 轮换且不写库，所以必须把 count
        # 一起给出去；文档 §四.7 的样例漏了这个字段，已回写修订。
        count=len(texts),
        # TD-31：全量下发供本地轮换（离线可用；不新增按需接口）。
        items=list(texts),
    )


def _card_status_counts(uow: UnitOfWork, owner_id: Optional[int], today) -> StatusCountsCard:
    """驾驶舱状态分布（§四.8，D-7）：顶层字段，不是第十张卡。

    today 桶 = `work_date == today`（遥测带是「今天的分布」，历史欠账归待办卡）；
    week 桶 = 自然周 [week_start, today]，含 note（分布环展示全部五态），与
    week_rate 分母（排 note/archived）用途不同，禁止互相对账。
    focus_min 委托 focus_between，与 done_today.focus_min 同一份谓词——
    同屏两个「今日专注」由构造相等，不靠两套 SQL 碰巧算得一样。
    """
    week_start = clock.week_start(today)

    def bucket(date_from, date_to) -> StatusBucket:
        by_status, total = uow.tasks.status_distribution(owner_id, date_from, date_to)
        return StatusBucket(
            by_status=by_status,
            total=total,
            focus_min=uow.tasks.focus_between(owner_id, date_from, date_to),
        )

    return StatusCountsCard(today=bucket(today, today), week=bucket(week_start, today))


# ── 信息管理三卡（M2-A 接真，信息管理.md §四）───────────────────────
def _ensure_z(value: Optional[str]) -> Optional[str]:
    """字符串时刻统一补 `Z`（本载荷的时区约定，见 schemas/overview.py 头部）。"""
    if not value:
        return None
    return value if value.endswith("Z") else f"{value}Z"


def _card_inbox(uow: UnitOfWork, owner_id: Optional[int], top_n: int) -> InboxCard:
    """收件箱卡（§四.9）：pending 计数 + 最近 top_n，与 `/captures?status=pending` 同谓词。"""
    data = info_service.inbox_summary(uow, owner_id, top_n=top_n)
    return InboxCard(
        count=data["count"],
        items=[
            InboxItem(
                id=item["id"],
                kind=item["kind"],
                content_short=item["content_short"],
                created_at=_ensure_z(item.get("created_at")),
            )
            for item in data["items"]
        ],
    )


def _card_schedule(uow: UnitOfWork, owner_id: Optional[int], today, top_n: int) -> ScheduleCard:
    """今日日程卡（§四.10）：谓词同 `/events?date=<today>`（跨天事件两头都在）。"""
    data = info_service.schedule_summary(uow, owner_id, today, top_n=top_n)
    return ScheduleCard(
        count=data["count"],
        items=[
            ScheduleItem(
                id=item["id"],
                title=item["title"],
                start_at=_ensure_z(item.get("start_at")),
                end_at=_ensure_z(item.get("end_at")),
                all_day=item["all_day"],
            )
            for item in data["items"]
        ],
    )


def _card_capture() -> CaptureCard:
    """快速收集入口卡（§四.11）：只回入口元信息，**不返回列表**。

    `desktop_only` 基准真（全局快捷键属桌面形态）；M2-C 起前端按桥状态覆盖标注（D-17）。
    """
    return CaptureCard()


# ── 降级隔离 ────────────────────────────────────────────────────────────
def _build_safely(uow: UnitOfWork, card: str, build: Callable[[], Any]) -> dict:
    """单卡失败只降级这一张（§三.2），且**必须包在 SAVEPOINT 里**。

    为什么要 `begin_nested()` 而不是裸 `try/except`——分后端说，别拿今天的侥幸当结论：

    - **SQLite（现在）**：语句级错误不会 abort 事务。实测「表不存在 / 列不存在 /
      唯一约束冲突」踩完，同一 session 后续查询正常返回——所以裸 `try/except` 在
      本库上**也能跑**，行为测试测不出区别（已经验证过，不要拿红/绿当依据）。
    - **PostgreSQL（M5 要切）**：任何语句报错会把整个事务置为 aborted，后续每条
      语句都报 `InFailedSqlTransaction` 直到显式回滚——那时就是「一张坏卡拖垮整屏」，
      正好违反本条要防的事。SAVEPOINT 是这一情形的标准解（回滚到保存点不会连带
      回滚外层事务），`project_repo` 对 INSERT 竞态用的是同一招。

    另有一层与方言无关的好处：卡内若已 flush 过一半，savepoint 会把它**整体回滚**，
    不会留下半个改动给下一张卡误读（首屏是只读的，但“只读”不能当隔离机制依赖）。

    异常只记日志不吞掉：满屏红灯却查不到原因，比报错更难修。
    """
    try:
        with uow.session.begin_nested():
            return available(build())
    except Exception:  # noqa: BLE001 - 有意兜住所有异常做局部降级
        logger.exception("首屏卡片装配失败，已局部降级：%s", card)
        return degraded(card)


def build_overview(
    uow: UnitOfWork,
    owner_id: Optional[int],
    *,
    now: Optional[Any] = None,
    top_n: int = 10,
) -> OverviewPayload:
    """出一个首屏快照。`now` 可注入（UTC 时刻）以便写时区边界用例（§八.3）。

    `today` 只有一个来源：`clock.local_today()` 按 `Settings.local_timezone` 换算，
    全模块不再出现第二个「今天」（§五.4，TD-26 的成因就是两处基准不一致）。
    """
    today = clock.local_today(now) if now is not None else clock.local_today()
    builders: Dict[str, Callable[[], Any]] = {
        "todo_open": lambda: _card_todo(uow, owner_id, today, top_n),
        "done_today": lambda: _card_done(uow, owner_id, today, top_n),
        "projects": lambda: _card_projects(uow, owner_id, today),
        "week_rate": lambda: _card_week(uow, owner_id, today),
        "outcomes": lambda: _card_outcomes(uow, owner_id, today),
        "quote": lambda: _card_quote(today),
        # M2-A 起信息域三卡接真（原先为 pending("M2") 占位）；
        # 空库时它们回真实的 0（captures/events 表已建），不再是「没做」
        "inbox": lambda: _card_inbox(uow, owner_id, top_n),
        "schedule": lambda: _card_schedule(uow, owner_id, today, top_n),
        "capture": lambda: _card_capture(),
    }

    cards: Dict[str, Any] = {name: _build_safely(uow, name, builder) for name, builder in builders.items()}

    # status_counts 是顶层字段（§四.8 / D-7），不进 cards：九卡键集不变。
    # 同样走 _build_safely 的 SAVEPOINT——它坏了只降级这一个字段，九卡不受影响。
    status_counts = _build_safely(uow, "status_counts", lambda: _card_status_counts(uow, owner_id, today))

    meta = OverviewMeta(
        date=today,
        week_start=clock.week_start(today),
        tz=get_settings().local_timezone,
        generated_at=f"{now_utc().isoformat()}Z",
        # 只用于诊断「这些数字是几点几分的世界」，不参与任何业务判断
        snapshot_cursor=uow.changes.max_cursor(owner_id),
    )
    return OverviewPayload(meta=meta, cards=cards, status_counts=status_counts)
