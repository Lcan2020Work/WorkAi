"""首位超级管理员引导（M4a，权限矩阵 §2.4 / §3.5）。

为什么必须是一次性 bootstrap 端点：授予 super_admin 需要现有 super_admin
（§2.1 条件② `role:assign(all)`），而首次启用登录时库中只有不可登录的虚拟
账号 local——不开口子就没有第一个超管。

边界：
- `bootstrap_status`：公开探测。auth_enabled=false 或库中已有任何非虚拟用户
  → needs_bootstrap=false（前端守卫据此放行单机形态与登录页）；
- `create_superadmin`：仅「开启登录 + 无非虚拟用户」时允许，重复调用 409；
  创建者自行设定密码（不是管理员发的临时口令），故 must_change_password=false
  并直接签发会话——响应与 /auth/login 同形；
- 「接管本机历史数据？」的询问在创建成功后由前端进行，执行走既有的幂等端点
  POST /admin/adopt-local-data（§2.4 第 2/3 步），本模块不写第二份迁移逻辑；
- 审计 `user.bootstrap_superadmin`（§2.3：危险操作留痕）在业务事务提交后
  独立写（同 admin_service 的事务纪律）。
"""
from datetime import timedelta
from typing import Optional

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ErrorCode, ValidationError
from app.core.security import (
    hash_password,
    new_refresh_token,
    sha256_hex,
    validate_password_strength,
)
from app.db.engine import session_scope
from app.db.models import RefreshToken, Role, User
from app.db.models.base import now_utc
from app.services import audit
from app.services.admin_service import VIRTUAL_USERNAME
from app.services.auth_service import build_token_payload

BOOTSTRAP_ACTION = "user.bootstrap_superadmin"


def _non_virtual_user_count() -> int:
    with session_scope() as session:
        return int(
            session.execute(
                select(func.count(User.id)).where(User.is_virtual.is_(False))
            ).scalar_one()
        )


def bootstrap_status() -> dict:
    """公开探测（类似 /auth/mode）：只暴露布尔值，不泄露账号细节。"""
    enabled = get_settings().auth_enabled
    return {
        "auth_enabled": enabled,
        "needs_bootstrap": enabled and _non_virtual_user_count() == 0,
    }


def create_superadmin(
    *,
    username: str,
    password: str,
    display_name: Optional[str] = None,
    device_name: Optional[str] = None,
) -> dict:
    """创建首位超级管理员并直接签发会话（创建即登录）。"""
    settings = get_settings()
    username = (username or "").strip()
    if not username:
        raise ValidationError("用户名不能为空")
    if username == VIRTUAL_USERNAME:
        # local 是 M0–M3 历史数据的锚点（§2.4），不允许被占用
        raise ConflictError("用户名 local 为系统保留")
    validate_password_strength(username, password)

    now = now_utc()
    with session_scope() as session:
        # 事务内复核：判定与写入不可跨事务（防御两个引导请求各建一个超管）
        if session.execute(
            select(func.count(User.id)).where(User.is_virtual.is_(False))
        ).scalar_one():
            raise AppError(
                "首位超级管理员已创建，引导入口已关闭",
                code=ErrorCode.SETUP_ALREADY_DONE,
                http_status=409,
            )
        if session.execute(
            select(User.id).where(User.username == username)
        ).scalar_one_or_none() is not None:
            raise ConflictError(f"用户名已存在：{username}")

        user = User(
            username=username,
            display_name=(display_name or "").strip()[:64] or username,
            role=Role.SUPER_ADMIN.value,
            password_hash=hash_password(password),
            # 密码由本人设定（不是管理员发的临时口令），无需首登改密
            must_change_password=False,
        )
        session.add(user)
        session.flush()
        refresh_raw = new_refresh_token()
        session.add(
            RefreshToken(
                user_id=user.id,
                token_hash=sha256_hex(refresh_raw),
                issued_at=now,
                expires_at=now + timedelta(days=settings.refresh_token_ttl_days),
                device_name=(device_name or "")[:120] or None,
            )
        )

    audit.record(
        BOOTSTRAP_ACTION,
        actor_id=user.id,
        actor_name=user.username,
        target_type="user",
        target_id=user.id,
        detail=f"username={username} role={Role.SUPER_ADMIN.value}",
    )
    return build_token_payload(user, refresh_raw)