"""组管理（AI助手与数据管理 §6.6，M4b-D）：`group:manage` 的组 CRUD 与成员编排。

§8.2 无环约定：建组允许 leader_id 为空 → 组先落库 → 再单独 PATCH 互绑 leader /
PUT 成员——避开「建组必须指定 leader，而 leader 又必须属于该组」的循环依赖。
leader 不必是成员：数据范围按 groups.leader_id ∪ group_members 并集计算
（policies.scope_owner_ids），两者天然兼容。

事务纪律与 admin_service 一致：业务写在一个 session_scope 原子完成，审计块外独立事务。
"""

from typing import Iterable, Optional

from sqlalchemy import delete, select

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.engine import session_scope
from app.db.models import Group, GroupMember, User
from app.services import audit

_UNSET = object()  # PATCH 哨兵：未提供的字段不修改（None 是合法值——清空 leader）


def _snapshot(session, group: Group) -> dict:
    members = (
        session.execute(select(GroupMember).where(GroupMember.group_id == group.id))
        .scalars()
        .all()
    )
    user_ids = [int(member.user_id) for member in members]
    users = (
        {
            int(user.id): user
            for user in session.execute(select(User).where(User.id.in_(user_ids))).scalars()
        }
        if user_ids
        else {}
    )
    leader = session.get(User, group.leader_id) if group.leader_id else None
    member_items = []
    for member in sorted(members, key=lambda m: int(m.user_id)):
        user = users.get(int(member.user_id))
        member_items.append(
            {
                "user_id": int(member.user_id),
                "username": user.username if user else None,
                "display_name": (user.display_name or user.username) if user else None,
                "role_in_group": member.role_in_group,
            }
        )
    return {
        "id": int(group.id),
        "name": group.name,
        "code": group.code,
        "description": group.description,
        "is_active": bool(group.is_active),
        "leader_id": int(group.leader_id) if group.leader_id else None,
        "leader_name": (leader.display_name or leader.username) if leader else None,
        "member_count": len(member_items),
        "members": member_items,
    }


def list_groups() -> list[dict]:
    """组列表（含成员清单）：组数少，一次取全量在内存组装，避免 N+1。"""
    with session_scope() as session:
        groups = session.execute(select(Group).order_by(Group.id)).scalars().all()
        return [_snapshot(session, group) for group in groups]


def _get_group(session, group_id: int) -> Group:
    group = session.get(Group, group_id)
    if group is None:
        raise NotFoundError("组不存在")
    return group


def _check_name_unique(session, name: str, *, exclude_id: Optional[int] = None) -> None:
    query = select(Group.id).where(Group.name == name)
    if exclude_id is not None:
        query = query.where(Group.id != exclude_id)
    if session.execute(query).scalar_one_or_none() is not None:
        raise ConflictError(f"组名已存在：{name}")


def _check_code_unique(session, code: Optional[str], *, exclude_id: Optional[int] = None) -> None:
    if not code:
        return
    query = select(Group.id).where(Group.code == code)
    if exclude_id is not None:
        query = query.where(Group.id != exclude_id)
    if session.execute(query).scalar_one_or_none() is not None:
        raise ConflictError(f"组代码已存在：{code}")


def create_group(
    actor: User,
    *,
    name: str,
    code: Optional[str] = None,
    description: Optional[str] = None,
    leader_id: Optional[int] = None,
) -> dict:
    """建组（§8.2 允许 leader 为空，后续 PATCH 互绑）。"""
    name = (name or "").strip()
    if not name:
        raise ValidationError("组名不能为空")
    with session_scope() as session:
        _check_name_unique(session, name)
        _check_code_unique(session, code)
        if leader_id is not None and session.get(User, leader_id) is None:
            raise NotFoundError("指定的组长用户不存在")
        group = Group(
            name=name[:80],
            code=(code or None),
            description=description,
            leader_id=leader_id,
        )
        session.add(group)
        session.flush()
        snapshot = _snapshot(session, group)

    audit.record(
        "group.create",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="group",
        target_id=snapshot["id"],
        detail=f"name={name} leader={leader_id}",
    )
    return {"group": snapshot}


def update_group(
    actor: User,
    group_id: int,
    *,
    name: object = _UNSET,
    code: object = _UNSET,
    description: object = _UNSET,
    leader_id: object = _UNSET,
    is_active: object = _UNSET,
) -> dict:
    """改组：未提供的字段不动；leader_id 显式传 None = 清空组长。"""
    changes = []
    with session_scope() as session:
        group = _get_group(session, group_id)
        if name is not _UNSET and name is not None:
            clean = str(name).strip()
            if not clean:
                raise ValidationError("组名不能为空")
            _check_name_unique(session, clean, exclude_id=group_id)
            if group.name != clean:
                changes.append(f"name:{group.name}->{clean}")
                group.name = clean[:80]
        if code is not _UNSET:
            clean_code = str(code).strip() if code else None
            _check_code_unique(session, clean_code, exclude_id=group_id)
            if group.code != clean_code:
                changes.append(f"code:{group.code}->{clean_code}")
                group.code = clean_code
        if description is not _UNSET and group.description != description:
            changes.append("description:changed")
            group.description = description
        if leader_id is not _UNSET:
            if leader_id is not None and session.get(User, int(leader_id)) is None:
                raise NotFoundError("指定的组长用户不存在")
            old = group.leader_id
            group.leader_id = int(leader_id) if leader_id is not None else None
            if old != group.leader_id:
                changes.append(f"leader:{old}->{group.leader_id}")
        if is_active is not _UNSET and bool(group.is_active) != bool(is_active):
            changes.append(f"active:{bool(group.is_active)}->{bool(is_active)}")
            group.is_active = bool(is_active)
        session.flush()
        snapshot = _snapshot(session, group)

    audit.record(
        "group.update",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="group",
        target_id=group_id,
        detail="; ".join(changes) or "no-change",
    )
    return {"group": snapshot}


def set_members(actor: User, group_id: int, user_ids: Iterable[int]) -> dict:
    """全量替换组成员（§6.6 PUT 语义）：多退少补，重复 id 去重。"""
    wanted = sorted({int(uid) for uid in (user_ids or [])})
    with session_scope() as session:
        group = _get_group(session, group_id)
        if wanted:
            found = set(session.execute(select(User.id).where(User.id.in_(wanted))).scalars())
            missing = [uid for uid in wanted if uid not in found]
            if missing:
                raise NotFoundError(f"用户不存在：{missing}")
        existing = set(
            session.execute(
                select(GroupMember.user_id).where(GroupMember.group_id == group_id)
            ).scalars()
        )
        to_remove = existing - set(wanted)
        if to_remove:
            session.execute(
                delete(GroupMember).where(
                    GroupMember.group_id == group_id,
                    GroupMember.user_id.in_(to_remove),
                )
            )
        for uid in wanted:
            if uid not in existing:
                session.add(GroupMember(group_id=group_id, user_id=uid))
        session.flush()
        snapshot = _snapshot(session, group)

    audit.record(
        "group.members",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="group",
        target_id=group_id,
        detail=f"members={len(wanted)} added={len(set(wanted) - existing)} removed={len(existing - set(wanted))}",
    )
    return {"group": snapshot}