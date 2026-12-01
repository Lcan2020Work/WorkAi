"""路由依赖注入。

M0/M1：未开启鉴权，返回本机占位用户（数据都归属它）。
M4：改为解析 Bearer JWT 得到真实用户，**函数签名保持不变**，路由零改动。
"""
from functools import lru_cache
from typing import Iterator

from sqlalchemy import select

from app.db.engine import session_scope
from app.db.models import Role, User
from app.db.uow import UnitOfWork

LOCAL_USERNAME = "local"


@lru_cache(maxsize=1)
def _local_user_id() -> int:
    """确保本机占位用户存在并返回其 id（首次调用落库，之后走缓存）。"""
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
        return int(user.id)


def get_current_user_id() -> int:
    """当前数据归属用户 id。M4 起由 JWT 解析。"""
    return _local_user_id()


def get_uow() -> Iterator[UnitOfWork]:
    """一个请求一个 UnitOfWork：正常退出提交，异常回滚。"""
    with UnitOfWork() as uow:
        yield uow
