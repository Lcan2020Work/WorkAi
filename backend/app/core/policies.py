"""权限点与数据范围（M4a 第 3 步；权限矩阵 §四 + §2.2 的唯一落点）。

权限矩阵 §四 把本文件命名为「`policies.py` 的唯一真源」；§2.2 裁决落地位置为
`core/security.py`，但该文件已承载密码/JWT 原语（单一职责），故权限点判定独立成
`core/policies.py`——与 §2.2 的 `require` + `scope_owner_ids` 契约逻辑等价，审计走
`services/audit.py`（§2.3 独立事务）。

- `ROLE_PERMISSIONS`：§四权限点总表的代码化。**改矩阵必须同步改这里**，反之亦然；
- `has_permission` / `require`：权限点判定；拒绝 → denied 审计 + 403 `ACL_DENIED`；
- `scope_owner_ids`：§2.2 数据范围算法（**唯一实现**，业务代码禁止自行展开）；
- `ensure_assign_capability`：`task:assign(group)` 的资源级判定（M-07：只有 leader
  能把任务写到组内成员名下，boss/admin/super_admin 也不行）；
- `ensure_role_assignable`：`role:assign` 的范围判定（§四 条件②：admin 只能授予
  member/leader/boss；admin/super_admin 需 `role:assign(all)`，仅 super_admin 持有）。

红线（§2.2 原文）：业务代码禁止 `if role == "leader"` 分支——一律
`require("<domain>:<action>")` + `scope_owner_ids()`。
"""

import logging
from typing import Callable, List, NoReturn, Optional

from fastapi import Depends
from sqlalchemy import select

from app.core.deps import get_current_user
from app.core.errors import ErrorCode, ForbiddenError
from app.db.engine import session_scope
from app.db.models import DATA_SCOPE, Group, GroupMember, Role, User
from app.services import audit

logger = logging.getLogger("workai.policies")

# ── §四 权限点总表（唯一真源）────────────────────────────────────────────
# 通配条目 `x:*` 表示「x: 前缀下全部权限点」，由 has_permission 做前缀匹配。
# 刻意不按角色写 if/else：权限点集合是数据，判定逻辑只有一份。
_OWN_WORK = {"task:read", "task:write", "outcome:read", "report:submit", "ai:use", "ranking:view"}
_MEMBER = _OWN_WORK | {
    "material:*",
    "capture:*",
    "experience:*",  # M3-A 经验素材：与 material 同纪律的个人资产
    "kb:write",
    "kb:read(published)",
    "review:write",
}
# 组范围读（leader/boss/admin/super_admin 同有；member 无）
_GROUP_READ = {"task:read(group)", "member:read(group)", "kb:read(group)", "insight:view(group)"}
_LEADER = (
    _MEMBER
    | _GROUP_READ
    | {
        "task:assign(group)",
        "report:review(group)",
        "review:read(fact)",
        "notify:send(group)",
    }
)
# boss：全员只读 + 自有任务读写（§四表第 1 行）；material/capture/kb:write 等一律无
_BOSS = (
    _OWN_WORK
    | _GROUP_READ
    | {
        "kb:read(published)",
        "review:read(fact)",
        "report:read(all)",
        "insight:view(all)",
        "ops:dashboard",
    }
)
_ADMIN = (
    _MEMBER
    | _GROUP_READ
    | {
        "review:read(fact)",
        "report:read(all)",
        "insight:view(all)",
        "user:manage",
        "group:manage",
        "role:assign",
        "backup:*",
        "settings:*",
        "audit:read",
        "rule:manage",
    }
)
_SUPER_ADMIN = _ADMIN | {
    # 条件②的技术承载：普通 role:assign 只够授予 member/leader/boss；
    # 授予 admin / super_admin 另需 role:assign(all)——五角色里只有超管持有。
    "role:assign(all)",
    "user:adopt_local",  # §2.4 local 历史数据接管的唯一执行者
    "db:reset",
    "secret:rotate",
    "registration:toggle",
    "vm:provision",
}

ROLE_PERMISSIONS = {
    Role.MEMBER.value: frozenset(_MEMBER),
    Role.LEADER.value: frozenset(_LEADER),
    Role.BOSS.value: frozenset(_BOSS),
    Role.ADMIN.value: frozenset(_ADMIN),
    Role.SUPER_ADMIN.value: frozenset(_SUPER_ADMIN),
}


def has_permission(user: User, permission: str) -> bool:
    """权限点判定（§四）；支持 `x:*` 前缀通配。未知角色按最小权限处理。"""
    granted = ROLE_PERMISSIONS.get(str(user.role), frozenset())
    if permission in granted:
        return True
    return any(item.endswith(":*") and permission.startswith(item[:-1]) for item in granted)


def scope_owner_ids(user: User) -> Optional[List[int]]:
    """§2.2 数据范围算法（唯一实现）。

    self  → [me.id]
    group → {我任组长的组 ∪ 我作为成员的组} 的全部成员 id 集合
            （groups.leader_id ∪ group_members，M4 口径；primary_group_id 不参与计算）
    all   → None（不过滤）

    只读查询、不写库：在业务 UoW 打开期间调用不会与 SQLite 写锁冲突（WAL 读并发）。
    """
    scope = DATA_SCOPE.get(str(user.role), "self")
    if scope == "all":
        return None
    if scope == "self":
        return [int(user.id)]

    with session_scope() as session:
        led_groups = set(session.execute(select(Group.id).where(Group.leader_id == user.id)).scalars())
        joined_groups = set(
            session.execute(select(GroupMember.group_id).where(GroupMember.user_id == user.id)).scalars()
        )
        group_ids = led_groups | joined_groups
        if not group_ids:
            # 无组可依：退化为 self（绝不退化成 all）
            return [int(user.id)]
        member_ids = set(
            session.execute(select(GroupMember.user_id).where(GroupMember.group_id.in_(group_ids))).scalars()
        )
        leader_ids = set(session.execute(select(Group.leader_id).where(Group.id.in_(group_ids))).scalars())
    ids = {int(i) for i in (member_ids | leader_ids) if i is not None}
    ids.add(int(user.id))
    return sorted(ids)


def deny(
    actor: Optional[User],
    permission: str,
    *,
    target_type: Optional[str] = None,
    target_id: object = None,
    message: str = "无权访问该资源",
    detail: Optional[str] = None,
) -> NoReturn:
    """§2.3 统一拒绝路径：先落 denied 审计（独立事务，业务回滚也留痕），再抛 403。

    调用时机都在业务写事务开始之前（鉴权/读校验），因此不会碰 SQLite 写锁。
    """
    if actor is not None:
        audit.record(
            permission,
            result="denied",
            actor_id=actor.id,
            actor_name=actor.username,
            target_type=target_type,
            target_id=target_id,
            detail=detail,
        )
    raise ForbiddenError(message, code=ErrorCode.ACL_DENIED)


def require(permission: str) -> Callable[..., User]:
    """FastAPI 依赖工厂：校验权限点，通过则返回当前用户对象（供 scope 计算复用）。"""

    def dependency(user: User = Depends(get_current_user)) -> User:
        if not has_permission(user, permission):
            deny(user, permission, detail=f"缺少权限点 {permission}")
        return user

    return dependency


def require_any(*permissions: str) -> Callable[..., User]:
    """任一权限点命中即放行（M3-A 读场景：作者凭 review:write、监督者凭 review:read(fact)）。

    正文级过滤仍由服务层 private 规则完成——这里只管「能否进入该域」。
    """

    def dependency(user: User = Depends(get_current_user)) -> User:
        if not any(has_permission(user, p) for p in permissions):
            deny(user, permissions[0], detail=f"缺少权限点 {' 或 '.join(permissions)}")
        return user

    return dependency


def ensure_role_assignable(actor: User, role: str) -> None:
    """分配角色（§四 条件②，防提权）：两层判定，拒绝一律 denied 审计 + 403。

    - 授予 member/leader/boss：需 `role:assign`（admin / super_admin）；
    - 授予 admin/super_admin：另需 `role:assign(all)`（仅 super_admin）——
      用权限点数据化条件②，业务代码不出现 `if actor.role == ...` 分支。
    """
    if not has_permission(actor, "role:assign"):
        deny(
            actor,
            "role:assign",
            target_type="role",
            target_id=role,
            message="无权分配角色",
            detail=f"尝试授予角色 {role}",
        )
    if role in (Role.ADMIN.value, Role.SUPER_ADMIN.value) and not has_permission(actor, "role:assign(all)"):
        deny(
            actor,
            "role:assign(all)",
            target_type="role",
            target_id=role,
            message="无权授予管理员角色",
            detail="admin 仅能分配 member/leader/boss（条件②）",
        )


def ensure_assign_capability(actor: User, target_owner_id: int) -> None:
    """写他人任务（M-07 / §四 `task:assign(group)`）：仅 leader 且目标在组范围内。

    - 目标 == 自己：自有任务（`task:write` 已由 require 校验），放行；
    - 无权分配（含 boss/admin/super_admin）或目标不在 scope → 403 + denied。
    """
    if int(target_owner_id) == int(actor.id):
        return
    scope = scope_owner_ids(actor) or []
    if not has_permission(actor, "task:assign(group)") or int(target_owner_id) not in scope:
        deny(
            actor,
            "task:assign(group)",
            target_type="user",
            target_id=target_owner_id,
            message="无权给该成员分配任务",
            detail="目标所有人不在可分配的数据范围内",
        )
