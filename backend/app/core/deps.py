"""身份与事务依赖：单机 local ↔ 上下文身份（M4a）。

M0–M3：未开启鉴权，数据归属本机虚拟用户 `local`（is_virtual=True / super_admin）。
M4a 起：请求身份由鉴权依赖写入 ContextVar（Week1 接 JWT）；`get_current_user_id()`
**签名保持不变**（ADR-007）——15 处路由的 Depends 零改动。
TD-11：`_ensure_local_user()` 刻意不再缓存（每次查库）——换库 / 恢复备份后
绝不返回陈旧 id，登录切换身份时也必须按当前上下文解析。
"""
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import AsyncIterator, Iterator, Optional

from fastapi import Header, HTTPException, Request
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode, UnauthorizedError
from app.core.security import decode_access_token, token_version
from app.db.engine import session_scope
from app.db.models import Role, User
from app.db.uow import UnitOfWork

LOCAL_USERNAME = "local"

# 当前请求/脚本上下文的用户（鉴权依赖 / acting_as 写入；None = 未设置）
_current_user: ContextVar[Optional[User]] = ContextVar("workai_current_user", default=None)


def set_current_user(user: Optional[User]) -> Token:
    """设置上下文用户，返回复位令牌（鉴权依赖：finally 里 reset_current_user）。"""
    return _current_user.set(user)


def reset_current_user(token: Token) -> None:
    _current_user.reset(token)


def clear_current_user() -> None:
    """清空上下文用户（测试的进程态重置与生命周期兜底用，不参与业务逻辑）。"""
    _current_user.set(None)


@contextmanager
def acting_as(user: User) -> Iterator[User]:
    """脚本 / 维护任务的显式身份：with acting_as(user): ...（M4a 起 bridge_logs --owner-id）。"""
    token = _current_user.set(user)
    try:
        yield user
    finally:
        _current_user.reset(token)


def _ensure_local_user() -> User:
    """确保本机占位用户存在并返回（首次调用落库）。

    TD-11：**不缓存**——换库 / 恢复备份后 id 必须按当前库重新解析。
    单行等值查询在 SQLite 上 <1ms，正确性优先于微优化。
    """
    with session_scope() as session:
        user = session.execute(
            select(User).where(User.username == LOCAL_USERNAME)
        ).scalar_one_or_none()
        if user is None:
            user = User(
                username=LOCAL_USERNAME,
                display_name="本机用户",
                role=Role.SUPER_ADMIN.value,
                is_virtual=True,
            )
            session.add(user)
            session.flush()
        # expire_on_commit=False：session 关闭后各列仍可读（detached 安全）
        return user


def get_current_user() -> User:
    """当前用户对象。上下文优先；单机模式回落本机用户；开启鉴权后无上下文 = 401。"""
    user = _current_user.get()
    if user is not None:
        return user
    if get_settings().auth_enabled:
        raise HTTPException(status_code=401, detail="未登录")
    return _ensure_local_user()


def get_current_user_id() -> int:
    """当前数据归属用户 id。签名不变（ADR-007）：M4a 解析上下文，M4 收尾换 JWT。"""
    return int(get_current_user().id)


async def authenticate(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> AsyncIterator[None]:
    """请求级鉴权依赖（M4a，权限矩阵 §2.1）：挂在业务路由组上（router.py）。

    - `auth_enabled=false`：直接放行——单机形态行为零变化；
    - `true`：`Authorization: Bearer <JWT>` → 校验签名/过期 → **每次查库**核对
      is_active 与 ver（改密后旧 token 失效就靠 ver；降权/停用靠查库实时生效）
      → 写入 ContextVar，供 15 处 `Depends(get_current_user_id)` 零改动读取；
    - `must_change_password=true` 的账号除 `/auth/*`（不在本依赖覆盖范围）外
      一律 403（M-15）：首次登录必须先把管理员给的临时密码改掉。

    必须是 **async 依赖**：ContextVar 的 set 要发生在事件循环的请求任务上下文里；
    sync 依赖跑在线程池（context 副本），set 不会传播回请求任务——后续
    get_current_user_id 将读不到身份，全部业务接口 401（实测踩过）。
    """
    if not get_settings().auth_enabled:
        yield
        return

    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError("未登录", code=ErrorCode.AUTH_TOKEN_INVALID)

    payload = decode_access_token(authorization.split(" ", 1)[1].strip())
    try:
        user_id = int(str(payload.get("sub")))
    except (TypeError, ValueError):
        raise UnauthorizedError(
            "登录凭据无效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID
        ) from None

    with session_scope() as session:
        user = session.get(User, user_id)

    if user is None or not user.is_active:
        raise UnauthorizedError(
            "账号不可用，请重新登录", code=ErrorCode.AUTH_ACCOUNT_INACTIVE
        )
    if payload.get("ver") != token_version(user.password_hash):
        raise UnauthorizedError(
            "登录凭据已失效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID
        )
    if user.must_change_password:
        # 403（非 401）：凭据有效但被业务规则拦截，前端据 code 引导改密（M-15）。
        # `/api/v1/auth/*` 是处理凭据问题自己的通道（改密/刷新/登出），必须网开一面:
        # 否则首登用户连改密路由都进不去，M-15 变成死锁。
        if not request.url.path.startswith("/api/v1/auth/"):
            raise AppError(
                "首次登录须先修改密码",
                code=ErrorCode.AUTH_PASSWORD_CHANGE_REQUIRED,
                http_status=403,
            )

    token = _current_user.set(user)
    try:
        yield
    finally:
        _current_user.reset(token)


def get_uow() -> Iterator[UnitOfWork]:
    """一个请求一个 UnitOfWork：正常退出提交，异常回滚。"""
    with UnitOfWork() as uow:
        yield uow