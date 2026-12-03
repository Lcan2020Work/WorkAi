"""用户管理与 local 数据接管（M4a 第 4 步，权限矩阵 §3.4 / §2.4）。

权限口径：
- 用户 CRUD / 重置密码 / 停用 / 解锁 → `user:manage`（admin / super_admin）；
- 分配角色 → 路由层 `role:assign` + 服务层 `ensure_role_assignable`（§四 条件②防提权：
  admin 仅 member/leader/boss 放行，admin/super_admin 需 `role:assign(all)`）；
- 接管 local 数据 → `user:adopt_local`（仅 super_admin，§2.4 唯一执行者）。

拒绝一律走 policies.deny：denied 审计 + 403 `ACL_DENIED`（与登录态 401 严格区分）。
"""
from typing import List

from fastapi import APIRouter, Depends

from app.core.policies import require
from app.db.models import User
from app.schemas.admin import (
    AdoptLocalOut,
    ResetPasswordOut,
    RoleAssignedOut,
    RoleAssignIn,
    UserActionResult,
    UserAdminOut,
    UserCreatedOut,
    UserCreateIn,
)
from app.schemas.common import ApiResponse
from app.services import admin_service

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=ApiResponse[List[UserAdminOut]])
def list_users(actor: User = Depends(require("user:manage"))):
    """用户列表（含虚拟账号，`is_virtual=true` 的由前端置灰）。"""
    return {"data": admin_service.list_users(), "meta": None}


@router.post("/users", status_code=201, response_model=ApiResponse[UserCreatedOut])
def create_user(payload: UserCreateIn, actor: User = Depends(require("user:manage"))):
    """建号：随机 12 位初始口令仅展示一次；首登强制改密（M-08）。"""
    return {
        "data": admin_service.create_user(
            actor,
            username=payload.username,
            role=payload.role,
            display_name=payload.display_name,
            job_title=payload.job_title,
        ),
        "meta": None,
    }


@router.post(
    "/users/{user_id}/reset-password", response_model=ApiResponse[ResetPasswordOut]
)
def reset_password(user_id: int, actor: User = Depends(require("user:manage"))):
    """重置密码：临时口令仅展示一次，目标全部会话撤销（M-08）。"""
    return {"data": admin_service.reset_password(actor, user_id), "meta": None}


@router.post(
    "/users/{user_id}/deactivate", response_model=ApiResponse[UserActionResult]
)
def deactivate_user(user_id: int, actor: User = Depends(require("user:manage"))):
    """停用：登录与既有会话立即失效（M-08「停用后登录 401」）。"""
    return {
        "data": admin_service.set_active(actor, user_id, active=False),
        "meta": None,
    }


@router.post("/users/{user_id}/activate", response_model=ApiResponse[UserActionResult])
def activate_user(user_id: int, actor: User = Depends(require("user:manage"))):
    """启用：恢复登录能力（停用不是删除，行保留）。"""
    return {
        "data": admin_service.set_active(actor, user_id, active=True),
        "meta": None,
    }


@router.post("/users/{user_id}/unlock", response_model=ApiResponse[UserActionResult])
def unlock_user(user_id: int, actor: User = Depends(require("user:manage"))):
    """解锁：连续失败锁定（M-13）的管理出口。"""
    return {"data": admin_service.unlock(actor, user_id), "meta": None}


@router.patch("/users/{user_id}/role", response_model=ApiResponse[RoleAssignedOut])
def assign_role(
    user_id: int,
    payload: RoleAssignIn,
    actor: User = Depends(require("role:assign")),
):
    """分配角色（M-09）：admin 授予 admin/super_admin → 403 + denied 审计。"""
    return {
        "data": admin_service.assign_role(actor, user_id, payload.role),
        "meta": None,
    }


@router.post("/adopt-local-data", response_model=ApiResponse[AdoptLocalOut])
def adopt_local_data(actor: User = Depends(require("user:adopt_local"))):
    """接管 local 历史数据（M-16 / §2.4）：幂等，行数不变，审计含行数。"""
    return {"data": admin_service.adopt_local_data(actor), "meta": None}