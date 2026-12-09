"""组长 / BOSS 今日看板聚合（M4b-C，AI助手与数据管理 §5.1）。

纪律（与 /overview 同款）：
- 不另立聚合 SQL：每成员的完成 / 逾期 / 专注数字分别复用
  `TaskRepository.done_between / open_until / focus_on`，与首屏卡片谓词逐字同源；
- 范围唯一实现 `scope_owner_ids`（权限矩阵 §2.2），本模块只做「成员清单 + 逐人套谓词」；
- 空态：leader 无组可依时 scope 已退化为 [self]（policies 口径），但看板语义是
  「看组员」——此时返回空列表 + note='no_group'，既不是 500 也不展示孤零零的自己。
"""

from datetime import date
from typing import List, Optional, Sequence, Tuple

from sqlalchemy import select

from app.core import clock
from app.db.models import Group, GroupMember, User
from app.db.uow import UnitOfWork


def _has_group(uow: UnitOfWork, user: User) -> bool:
    """leader 是否有组可依（任组长或作为成员）。all 范围的 boss/admin 不检查。"""
    led = uow.session.execute(select(Group.id).where(Group.leader_id == user.id)).first()
    joined = uow.session.execute(
        select(GroupMember.group_id).where(GroupMember.user_id == user.id)
    ).first()
    return led is not None or joined is not None


def build_members_today(
    uow: UnitOfWork,
    user: User,
    scope: Optional[Sequence[int]],
    *,
    today: Optional[date] = None,
) -> Tuple[List[dict], Optional[str]]:
    """返回 `(members, note)`；note='no_group' 仅组长无组可依时出现。"""
    day = today or clock.local_today()
    start_utc, end_utc = clock.day_bounds_utc(day)

    if scope is None:  # all：全员（active 且非 virtual 占位账号）
        stmt = (
            select(User)
            .where(User.is_active.is_(True), User.is_virtual.is_(False))
            .order_by(User.username.asc())
        )
    else:
        if not _has_group(uow, user):
            return [], "no_group"
        ids = [int(i) for i in scope]
        stmt = (
            select(User)
            .where(User.id.in_(ids), User.is_active.is_(True), User.is_virtual.is_(False))
            .order_by(User.username.asc())
        )
    members = list(uow.session.execute(stmt).scalars().all())

    reviewers = uow.reviews.owners_with_daily_final(scope, day)

    rows: List[dict] = []
    for member in members:
        # count 不受 limit 影响（与首屏卡片同口径），limit=1 只为不取明细
        done_count, _ = uow.tasks.done_between(member.id, start_utc, end_utc, limit=1)
        _, overdue_count, _ = uow.tasks.open_until(member.id, day, limit=1)
        rows.append(
            {
                "user_id": member.id,
                "username": member.username,
                "display_name": member.display_name or member.username,
                "role": member.role,
                "done_today": done_count,
                "open_overdue": overdue_count,
                "focus_min_today": uow.tasks.focus_on(member.id, day),
                "last_activity_at": uow.tasks.last_activity_at(member.id),
                "review_submitted_today": member.id in reviewers,
            }
        )
    return rows, None