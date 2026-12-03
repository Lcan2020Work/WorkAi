"""用户管理与 local 数据接管（M4a 第 4 步，权限矩阵 §3.4 / §2.1 / §2.4）。

事务纪律与 auth_service 一致：
- 业务写在一个 `with session_scope()` 里原子完成（建号 / 重置 / 停用 / 改角色 / 接管）；
- 审计（§2.3）一律放在块外独立事务写，避免 SQLite 同文件双连接写锁互等；
- 权限范围判定（ensure_role_assignable）必须在事务打开**之前**调用——deny 内部
  自己开审计事务（denied 记录即使业务回滚也要留痕）。

防护口径：
- 虚拟账号 `local` 不参与账号管理（它只走 §2.4 接管动作）；
- 不能停用 / 修改自己的角色（避免管理员把自己锁在门外或自降权限）；
- 停用 / 重置密码会撤销目标用户全部未撤销 refresh 会话（与改密同口径）。
"""
from typing import Dict, Optional

from sqlalchemy import select, update

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.policies import ensure_role_assignable
from app.core.security import generate_password, hash_password
from app.db.engine import session_scope
from app.db.models import Base, RefreshToken, Role, User
from app.db.models.base import now_utc
from app.services import audit

VIRTUAL_USERNAME = "local"


def _serialize(user: User) -> dict:
    return {
        "id": int(user.id),
        "username": user.username,
        "display_name": user.display_name or "",
        "role": user.role,
        "job_title": user.job_title,
        "primary_group_id": user.primary_group_id,
        "is_active": bool(user.is_active),
        "is_virtual": bool(user.is_virtual),
        "must_change_password": bool(user.must_change_password),
        "failed_count": int(user.failed_count or 0),
        "locked_until": user.locked_until,
        "last_login_at": user.last_login_at,
    }


def _validate_role(role: str) -> str:
    try:
        return Role(role).value
    except ValueError:
        raise ValidationError(f"未知角色：{role}") from None


def _get_target(session, user_id: int) -> User:
    """单读目标用户：不存在 404；虚拟账号不参与管理 409。"""
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("用户不存在")
    if user.is_virtual:
        raise ConflictError("虚拟账号不参与账号管理（local 历史数据请走接管动作）")
    return user


def _revoke_sessions(session, user_id: int, now) -> int:
    return (
        session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        ).rowcount
        or 0
    )


def list_users() -> list[dict]:
    """用户列表（管理面）：含虚拟账号，`is_virtual` 字段供前端置灰。"""
    with session_scope() as session:
        users = session.execute(select(User).order_by(User.id)).scalars().all()
        return [_serialize(user) for user in users]


def create_user(
    actor: User,
    *,
    username: str,
    role: str = Role.MEMBER.value,
    display_name: Optional[str] = None,
    job_title: Optional[str] = None,
) -> dict:
    """建号（§2.1）：服务端生成随机 12 位初始口令，仅本次响应展示一次。

    `must_change_password=True`：首登必须先改密（M-15）。
    """
    username = (username or "").strip()
    if not username:
        raise ValidationError("用户名不能为空")
    if username == VIRTUAL_USERNAME:
        # local 是 M0–M3 历史数据的锚点（§2.4），不允许被普通账号占用
        raise ConflictError("用户名 local 为系统保留")
    role = _validate_role(role)
    ensure_role_assignable(actor, role)  # 拒绝 → denied 审计 + 403（事务外）

    initial_password = generate_password()
    with session_scope() as session:
        exists = session.execute(
            select(User.id).where(User.username == username)
        ).scalar_one_or_none()
        if exists is not None:
            raise ConflictError(f"用户名已存在：{username}")
        user = User(
            username=username,
            display_name=(display_name or username)[:64],
            role=role,
            job_title=job_title,
            password_hash=hash_password(initial_password),
            must_change_password=True,
        )
        session.add(user)
        session.flush()
        created = _serialize(user)

    audit.record(
        "user.create",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=created["id"],
        detail=f"username={username} role={role}",
    )
    return {"user": created, "initial_password": initial_password}


def reset_password(actor: User, user_id: int) -> dict:
    """重置密码：新临时口令 + 首登强制改密 + 撤销全部会话（旧密码立即失效）。"""
    new_password = generate_password()
    now = now_utc()
    with session_scope() as session:
        target = _get_target(session, user_id)
        target.password_hash = hash_password(new_password)
        target.must_change_password = True
        target.failed_count = 0
        target.locked_until = None
        revoked = _revoke_sessions(session, user_id, now)
        snapshot = _serialize(target)

    audit.record(
        "user.reset_password",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=user_id,
        detail=f"已撤销 {revoked} 个会话，临时密码仅展示一次",
    )
    return {
        "user": snapshot,
        "initial_password": new_password,
        "revoked_sessions": revoked,
    }


def set_active(actor: User, user_id: int, *, active: bool) -> dict:
    """停用 / 启用；停用即撤销目标全部会话（与鉴权层 is_active 检查双保险）。"""
    if not active and int(user_id) == int(actor.id):
        raise ConflictError("不能停用当前登录账号")
    now = now_utc()
    with session_scope() as session:
        target = _get_target(session, user_id)
        target.is_active = active
        revoked = 0 if active else _revoke_sessions(session, user_id, now)
        snapshot = _serialize(target)

    audit.record(
        "user.activate" if active else "user.deactivate",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=user_id,
        detail=f"revoked={revoked}",
    )
    return {"user": snapshot, "revoked_sessions": revoked}


def unlock(actor: User, user_id: int) -> dict:
    """解锁：清零失败计数与锁定截止（M-13 的管理出口）。"""
    with session_scope() as session:
        target = _get_target(session, user_id)
        target.failed_count = 0
        target.locked_until = None
        snapshot = _serialize(target)

    audit.record(
        "user.unlock",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=user_id,
    )
    return {"user": snapshot}


def assign_role(actor: User, user_id: int, role: str) -> dict:
    """改角色：范围判定走 §四 条件②（admin 仅 member/leader/boss，super_admin 全部）。

    权限点判定每次请求按库内角色实时生效（policies 读 DB 用户），无需等令牌过期。
    """
    role = _validate_role(role)
    ensure_role_assignable(actor, role)
    if int(user_id) == int(actor.id):
        raise ConflictError("不能修改自己的角色，请由其他管理员操作")
    with session_scope() as session:
        target = _get_target(session, user_id)
        previous = target.role
        target.role = role
        snapshot = _serialize(target)

    audit.record(
        "user.assign_role",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=user_id,
        detail=f"{previous}→{role}",
    )
    return {"user": snapshot}


def adopt_local_data(actor: User) -> dict:
    """§2.4 local 历史数据接管：单事务把全业务表 owner_id 从 local 迁到 actor。

    - 枚举 `Base.metadata` 中所有带 `owner_id` 列的表（业务表基线，legacy 旧表无归属列）；
    - `local` 退役（is_active=False）但保留行——可逆，历史审计仍可追溯；
    - 幂等：重复调用已迁移行数为 0；local 不存在时同样返回 0 行。
    """
    moved_tables: Dict[str, int] = {}
    local_id: Optional[int] = None
    with session_scope() as session:
        local = session.execute(
            select(User).where(
                User.username == VIRTUAL_USERNAME,
                User.is_virtual.is_(True),
            )
        ).scalar_one_or_none()
        if local is not None:
            local_id = int(local.id)
            if local_id != int(actor.id):
                for table in Base.metadata.sorted_tables:
                    if "owner_id" not in table.columns:
                        continue
                    moved = session.execute(
                        update(table)
                        .where(table.c.owner_id == local_id)
                        .values(owner_id=int(actor.id))
                    ).rowcount
                    if moved:
                        moved_tables[table.name] = moved
            local.is_active = False  # 退役但保留行（§2.4 可逆）

    total = sum(moved_tables.values())
    audit.record(
        "user.adopt_local",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=local_id,
        detail=f"rows={total} tables={len(moved_tables)} local_id={local_id}",
    )
    return {"local_user_id": local_id, "moved": total, "tables": moved_tables}