"""身份与事务依赖：单机 local ↔ 上下文身份（M4a）。

M0–M3：未开启鉴权，数据归属本机虚拟用户 `local`（is_virtual=True / super_admin）。
M4a 起：请求身份由鉴权依赖写入 ContextVar（Week1 接 JWT）；`get_current_user_id()`
**签名保持不变**（ADR-007）——15 处路由的 Depends 零改动。
TD-11：`_ensure_local_user()` 刻意不再缓存（每次查库）——换库 / 恢复备份后
绝不返回陈旧 id，登录切换身份时也必须按当前上下文解析。
"""

import asyncio
import weakref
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

# 写请求串行化闸门（M5-E）：按事件循环惰性创建——TestClient 每个用例一个 loop，
# 全局单例 Lock 跨 loop 复用在 Python 3.10+ 直接 RuntimeError。
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_write_gates: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_write_gate() -> asyncio.Lock:
    """取当前事件循环的写闸门（只在 loop 线程访问，无需加锁）。"""
    loop = asyncio.get_running_loop()
    gate = _write_gates.get(loop)
    if gate is None:
        gate = asyncio.Lock()
        _write_gates[loop] = gate
    return gate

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
    """脚本 / 维护任务的显式身份：with acting_as(user): ...（脚本越过请求上下文造数时用）。"""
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
        user = session.execute(select(User).where(User.username == LOCAL_USERNAME)).scalar_one_or_none()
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
        raise UnauthorizedError("登录凭据无效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID) from None

    with session_scope() as session:
        user = session.get(User, user_id)

    if user is None or not user.is_active:
        raise UnauthorizedError("账号不可用，请重新登录", code=ErrorCode.AUTH_ACCOUNT_INACTIVE)
    if payload.get("ver") != token_version(user.password_hash):
        raise UnauthorizedError("登录凭据已失效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID)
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


async def get_uow(request: Request) -> AsyncIterator[UnitOfWork]:
    """一个请求一个 UnitOfWork：正常退出提交，异常回滚；写请求在事件循环侧串行化。

    M5-E 容量加固（50 并发写压测实测基线 ok 181 / SQLITE_BUSY 69 / P95 6.9s）：
    - 根因一：SQLite 单写者——写事务从首个 DML 一直持有到响应校验完后的 commit，
      并发写者同时扑上去会在 busy_timeout=5000ms 上不公平竞争，成批失败；
    - 根因二（为什么不能在连接层放阻塞锁）：等待者阻塞在 anyio 线程池线程里会占满
      默认 40 令牌，而持锁请求的响应校验（FastAPI serialize_response →
      run_in_threadpool）与收尾 commit 还要令牌 → 互锁，只能靠 30s 连接池超时打散；
    - 方案：写请求（非 GET/HEAD/OPTIONS）在 `yield` 前 `await` 事件循环侧锁、在
      commit/rollback 后释放——等待挂在事件循环上不占令牌，同一时刻只有一个 uow 写
      事务在写库；读请求不拿锁，WAL 下读写互不阻塞、照常并发；
    - 边界：锁是进程内的（单 worker 部署）；不经 get_uow 的写路径（sync push 逐条
      事务、assistant tool-call、后台 jobs）仍靠 busy_timeout——写事务窗口已被压到
      毫秒级，偶发碰撞在 5s 内自然化解。

    端点异常由 FastAPI 回注到 `yield` 处（0.165 实测），走 rollback、不会误提交；
    GeneratorExit/CancelledError 同样走 rollback（BaseException），绝不半提交。
    """
    gate: Optional[asyncio.Lock] = None
    if request.method not in _READ_METHODS:
        gate = _get_write_gate()
        await gate.acquire()
    uow = UnitOfWork()
    try:
        yield uow
        uow.commit()
    except BaseException:
        uow.rollback()
        raise
    finally:
        uow.close()
        if gate is not None:
            gate.release()
