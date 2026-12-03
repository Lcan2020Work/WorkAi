"""身份与事务依赖：单机 local ↔ 上下文身份（M4a）。

M0–M3：未开启鉴权，数据归属本机虚拟用户 `local`（is_virtual=True / super_admin）。
M4a 起：请求身份由鉴权依赖写入 ContextVar（Week1 接 JWT）；`get_current_user_id()`
**签名保持不变**（ADR-007）——15 处路由的 Depends 零改动。
TD-11：`_ensure_local_user()` 刻意不再缓存（每次查库）——换库 / 恢复备份后
绝不返回陈旧 id，登录切换身份时也必须按当前上下文解析。
"""
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator, Optional

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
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


def get_uow() -> Iterator[UnitOfWork]:
    """一个请求一个 UnitOfWork：正常退出提交，异常回滚。"""
    with UnitOfWork() as uow:
        yield uow