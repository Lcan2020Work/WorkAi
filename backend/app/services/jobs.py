"""每日作业（M4b-C，AI助手与数据管理 §5.3 / D-34）。

三个作业（keeper 与 `scripts/run_job.py` 共用本模块函数——不允许两条实现漂移，L-03/L-04）：

- `overdue_alerts`（09:30）：有逾期（未完结且 `work_date < 今日`，与 /overview
  `open_until` 欠账口径一致）的成员 → 通知本人一条汇总 + 组长摘要；
- `review_reminder`（18:30）：今日 `daily` 复盘未成稿（无记录或 `status=draft`，
  判据复用 `owners_with_daily_final`）的成员 → 通知本人 + 组长名单汇总；
- `recurrence_topup`（00:05，固定时刻不进设置页）：重复日程物化窗口顺延
  （今天起 90 天，幂等「存在即跳过」；信息管理 §三.3，TD-37）。

纪律：
- 幂等键 `app_settings['job_done:<name>:<YYYY-MM-DD>']`（本地日界，clock.py 换算）；
- 通知走 ORM 同事务（定向 user_id）；任务/复盘口径复用现有仓储，不另写 SQL 谓词；
- keeper 每 60s 醒一次，当天到点且未跑的作业补跑（启动/睡醒均覆盖），
  不引 APScheduler（D-34 零新依赖）。
"""

import asyncio
import logging
from datetime import date, datetime, time
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select

from app.core import clock
from app.db.models import Group, GroupMember, Notification, User
from app.db.models.setting import get_setting, put_setting
from app.db.uow import UnitOfWork
from app.modules.info import service as info_service
from app.services import notify_schedule

logger = logging.getLogger("workai.jobs")

JOB_NAMES = ("overdue_alerts", "review_reminder", "recurrence_topup")
# 固定时刻作业的到点时间（不进 /settings/notify 两键真源：用户无需配置）
FIXED_JOB_TIMES = {"recurrence_topup": time(0, 5)}

# 到点时刻（本地时区 HH:MM）自 M4b-E 起由 notify_schedule 统一托管
# （app_settings['notify.schedule']，与 /settings/notify 同源，§七）：run_due
# 每轮读取，设置页改完 keeper 下一轮即生效，不再有第二份常量。
KEEPER_INTERVAL_SEC = 60


def marker_key(name: str, day: date) -> str:
    return f"job_done:{name}:{day.isoformat()}"


def is_done(name: str, day: date) -> bool:
    return bool(get_setting(marker_key(name, day), False))


def mark_done(name: str, day: date) -> None:
    put_setting(marker_key(name, day), True)


# ── 公共零件 ──────────────────────────────────────────────────────────
def _notify(session: Any, user_id: int, *, title: str, body: str, source: str) -> None:
    """同事务写站内通知（定向投递；与批注/提交通知同一张表）。"""
    session.add(
        Notification(
            user_id=int(user_id),
            level="info",
            title=title,
            body=body,
            source_type="job",
            source_id=source,
        )
    )


def _active_members(uow: UnitOfWork) -> List[User]:
    """作业对象：active 且非 virtual 的真人账号（virtual 是单机数据锚点，不发通知）。"""
    stmt = (
        select(User)
        .where(User.is_active.is_(True), User.is_virtual.is_(False))
        .order_by(User.id.asc())
    )
    return list(uow.session.execute(stmt).scalars().all())


def _display(user: User) -> str:
    return user.display_name or user.username


def _leaders_map(uow: UnitOfWork) -> Dict[int, Set[int]]:
    """成员 → 组长集合（group_members × groups.leader_id）；自己任自己组长的不收摘要。"""
    rows = uow.session.execute(
        select(GroupMember.user_id, Group.leader_id)
        .join(Group, Group.id == GroupMember.group_id)
        .where(Group.leader_id.is_not(None))
    ).all()
    mapping: Dict[int, Set[int]] = {}
    for user_id, leader_id in rows:
        if user_id is None or leader_id is None:
            continue
        member, leader = int(user_id), int(leader_id)
        if member == leader:
            continue
        mapping.setdefault(member, set()).add(leader)
    return mapping


def _digest_to_leaders(
    uow: UnitOfWork,
    entries: Dict[int, str],
    *,
    title_tpl: str,
    body_prefix: str,
) -> int:
    """把「成员 → 摘要片段」按组长聚合发送；返回实际通知的组长数。"""
    if not entries:
        return 0
    leaders = _leaders_map(uow)
    summary: Dict[int, List[str]] = {}
    for member_id, snippet in entries.items():
        for leader_id in leaders.get(member_id, ()):
            summary.setdefault(leader_id, []).append(snippet)
    for leader_id, items in summary.items():
        _notify(
            uow.session,
            leader_id,
            title=title_tpl.format(n=len(items)),
            body=f"{body_prefix}：{'、'.join(items)}",
            source=body_prefix,
        )
    return len(summary)


# ── 作业体 ────────────────────────────────────────────────────────────
def _run_overdue_alerts(uow: UnitOfWork, day: date) -> Dict[str, Any]:
    """逾期提醒：本人汇总 + 组长摘要（口径 = open_until 的 overdue_count）。"""
    overdue: Dict[int, int] = {}
    entries: Dict[int, str] = {}
    for member in _active_members(uow):
        _, count, _ = uow.tasks.open_until(member.id, day, limit=1)
        if not count:
            continue
        overdue[int(member.id)] = count
        entries[int(member.id)] = f"{_display(member)}({count})"
        _notify(
            uow.session,
            member.id,
            title=f"你有 {count} 项逾期任务",
            body="今天先把逾期项处理或顺延；逾期口径与「今日任务」一致（未完结且工作日早于今天）。",
            source=f"overdue:{day.isoformat()}",
        )
    digest = _digest_to_leaders(
        uow,
        entries,
        title_tpl="组内逾期提醒：{n} 人",
        body_prefix=f"逾期 {day.isoformat()}",
    )
    return {"members_notified": len(overdue), "leaders_notified": digest}


def _run_review_reminder(uow: UnitOfWork, day: date) -> Dict[str, Any]:
    """复盘提醒：今日 daily 未成稿（无记录或 draft）的本人提醒 + 组长名单。"""
    submitted = uow.reviews.owners_with_daily_final(None, day)
    missing: List[User] = [m for m in _active_members(uow) if int(m.id) not in submitted]
    entries: Dict[int, str] = {}
    for member in missing:
        entries[int(member.id)] = _display(member)
        _notify(
            uow.session,
            member.id,
            title="今天还没写复盘",
            body="花 3 分钟回顾今日：做对了什么、待改进什么、明天第一件事（每日复盘定稿即算完成）。",
            source=f"review:{day.isoformat()}",
        )
    digest = _digest_to_leaders(
        uow,
        entries,
        title_tpl="组内今日复盘：{n} 人未写",
        body_prefix=f"未写 {day.isoformat()}",
    )
    return {"members_notified": len(missing), "leaders_notified": digest}


def _run_recurrence_topup(uow: UnitOfWork, day: date) -> Dict[str, Any]:
    """重复日程滚动补齐：全部活跃规则的物化窗口随本地日顺延一天。"""
    return info_service.topup_recurrences(uow)


RUNNERS = {
    "overdue_alerts": _run_overdue_alerts,
    "review_reminder": _run_review_reminder,
    "recurrence_topup": _run_recurrence_topup,
}


# ── 对外入口（keeper 与 run_job.py 共用）─────────────────────────────
def run(name: str, day: Optional[date] = None, *, force: bool = False) -> Dict[str, Any]:
    """执行一次作业（同日同名幂等；重复调用返回 already_done）。"""
    if name not in JOB_NAMES:
        raise ValueError(f"未知作业：{name}（可选：{', '.join(JOB_NAMES)}）")
    target = day or clock.local_today()
    if not force and is_done(name, target):
        return {"job": name, "date": target.isoformat(), "status": "already_done"}
    with UnitOfWork() as uow:
        stats = RUNNERS[name](uow, target)
    # 幂等标记在业务提交之后写（put_setting 自开连接）：崩溃窗口偏向「重跑」而非「漏发告警后永不补」
    mark_done(name, target)
    logger.info("作业完成 name=%s date=%s stats=%s", name, target, stats)
    return {"job": name, "date": target.isoformat(), "status": "done", **stats}


def run_due(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """keeper 巡检：本地时间已过点且当日未跑 → 补跑；返回本轮实际执行的作业。"""
    local_now = now or datetime.now(clock.local_tz())
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=clock.local_tz())
    day = local_now.date()
    schedule = notify_schedule.job_times()
    schedule.update(FIXED_JOB_TIMES)
    results: List[Dict[str, Any]] = []
    for name in JOB_NAMES:
        if local_now.time() < schedule[name] or is_done(name, day):
            continue
        try:
            results.append(run(name, day))
        except Exception:  # noqa: BLE001 —— 单个作业失败不拖垮 keeper，下一轮重试
            logger.exception("作业执行失败 name=%s date=%s", name, day)
    return results


async def keeper(interval_sec: int = KEEPER_INTERVAL_SEC) -> None:
    """每日定点作业守护（D-34）：与 template_runner.keeper 并列挂 lifespan。

    run_due 含 SQLite 短写事务，放 to_thread 避免阻塞事件循环。
    启动即巡检一次：服务在 09:30 之后才开机，当天错过的那次在这里补跑。
    """
    while True:
        try:
            await asyncio.to_thread(run_due)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("作业 keeper 巡检失败")
        await asyncio.sleep(interval_sec)