"""登录会话服务（M4a，权限矩阵 §2.1）：login / refresh / logout。

事务边界（与 §2.3 审计口径配套）：
- 失败计数/锁定必须**持久化后再抛 401**：若在同一事务里 raise，session_scope 会
  回滚把计数吞掉——「连续 5 次失败锁定」永远凑不满（M-13 会红）；
- 审计在业务事务提交之后独立写（services/audit.py），不在 with 块内调用；
- refresh 轮换 = 撤销旧行 + 插入新行，同一事务原子完成；重放检测命中后
  撤销该用户**全部**未撤销会话（泄漏令牌的最保守处置）。

登录错误文案统一为「用户名或密码错误」，不区分「用户不存在 / 密码错」，防枚举。
锁定与停用是管理员可见的状态，给明确文案便于用户求助。
"""

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.errors import ErrorCode, UnauthorizedError
from app.core.policies import ROLE_PERMISSIONS
from app.core.security import (
    create_access_token,
    hash_password,
    new_refresh_token,
    sha256_hex,
    validate_password_strength,
    verify_password,
)
from app.db.engine import session_scope
from app.db.models import RefreshToken, User
from app.db.models.base import now_utc
from app.services import audit, user_prefs

INVALID_CREDENTIALS = "用户名或密码错误"


def _user_payload(user: User) -> dict:
    return {
        "id": int(user.id),
        "username": user.username,
        "display_name": user.display_name or "",
        "role": user.role,
        "must_change_password": bool(user.must_change_password),
        # M4b-E：登录即带个人偏好（users.ext 三键白名单，user_prefs 唯一真源），
        # 前端据 default_page 直达默认首屏
        "preferences": user_prefs.normalize(user.ext),
        # M4b-F 走查补充：权限点原样下发（含 `x:*` 通配，不展开）——前端 can() 同构
        # policies.has_permission 做预防性渲染；本地篡改只影响 UI，后端 require 仍强制
        "permissions": sorted(ROLE_PERMISSIONS.get(str(user.role), frozenset())),
    }


def build_token_payload(user: User, refresh_raw: str) -> dict:
    """登录 / 刷新 / 首位超管引导共用的令牌响应体（字段口径只此一处）。"""
    settings = get_settings()
    return {
        "access_token": create_access_token(user),
        "refresh_token": refresh_raw,
        "token_type": "bearer",
        "expires_in": settings.access_token_ttl_min * 60,
        "user": _user_payload(user),
    }


def _issue_refresh(session, user_id: int, device_name: Optional[str], now: datetime) -> str:
    """签发不透明 refresh token：明文只进响应，库内只留 sha256。"""
    settings = get_settings()
    raw = new_refresh_token()
    session.add(
        RefreshToken(
            user_id=user_id,
            token_hash=sha256_hex(raw),
            issued_at=now,
            expires_at=now + timedelta(days=settings.refresh_token_ttl_days),
            device_name=(device_name or "")[:120] or None,
        )
    )
    return raw


def login(username: str, password: str, device_name: Optional[str] = None) -> dict:
    settings = get_settings()
    now = now_utc()

    with session_scope() as session:
        # expire_on_commit=False：离开事务后简单列仍可读（detached 安全）
        user = session.execute(select(User).where(User.username == username)).scalar_one_or_none()

    if user is None or user.is_virtual:
        # 虚拟用户 local 永远不能登录（它是单机形态的数据锚点）
        audit.record(
            "auth.login",
            result="denied",
            actor_name=username,
            detail="用户不存在或为虚拟账号",
        )
        raise UnauthorizedError(INVALID_CREDENTIALS, code=ErrorCode.AUTH_INVALID_CREDENTIALS)

    if not user.is_active:
        audit.record(
            "auth.login",
            result="denied",
            actor_id=user.id,
            actor_name=username,
            detail="账号已停用",
        )
        raise UnauthorizedError("账号已停用，请联系管理员", code=ErrorCode.AUTH_ACCOUNT_INACTIVE)

    if user.locked_until is not None and now < user.locked_until:
        # 锁定期间正确密码同样拒绝（M-13）；locked_until 是 UTC naive，不直接展示给用户
        audit.record(
            "auth.login",
            result="denied",
            actor_id=user.id,
            actor_name=username,
            detail="锁定期内登录尝试",
        )
        raise UnauthorizedError(
            f"账号已锁定，请 {settings.login_lock_minutes} 分钟后再试",
            code=ErrorCode.AUTH_ACCOUNT_LOCKED,
        )

    if not verify_password(password, user.password_hash):
        # 失败计数先落库再抛错（独立事务），否则回滚会让计数永远为零
        with session_scope() as session:
            db_user = session.get(User, user.id)
            db_user.failed_count = (db_user.failed_count or 0) + 1
            locked = db_user.failed_count >= settings.login_fail_limit
            if locked:
                db_user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
            failed_count = db_user.failed_count
        audit.record(
            "auth.login",
            result="denied",
            actor_id=user.id,
            actor_name=username,
            detail=(
                f"密码错误达上限（{failed_count} 次），已锁定"
                if locked
                else f"密码错误（第 {failed_count} 次）"
            ),
        )
        raise UnauthorizedError(INVALID_CREDENTIALS, code=ErrorCode.AUTH_INVALID_CREDENTIALS)

    with session_scope() as session:
        session.execute(
            update(User)
            .where(User.id == user.id)
            .values(failed_count=0, locked_until=None, last_login_at=now)
        )
        refresh_raw = _issue_refresh(session, user.id, device_name, now)

    audit.record(
        "auth.login",
        actor_id=user.id,
        actor_name=user.username,
        detail=f"device={device_name or '-'}",
    )
    # password_hash / role 未在上面的 UPDATE 里变，ver 仍与库一致
    return build_token_payload(user, refresh_raw)


def refresh(refresh_token: str) -> dict:
    now = now_utc()
    replay = False

    with session_scope() as session:
        row = session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(refresh_token))
        ).scalar_one_or_none()
        if row is None:
            raise UnauthorizedError("刷新令牌无效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID)
        user = session.get(User, row.user_id)
        if row.revoked_at is not None:
            # 已撤销令牌再次出现 = 泄漏重放：撤销该用户全部未撤销会话（§2.1 最保守处置）
            session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == row.user_id,
                    RefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            replay = True
        elif row.expires_at <= now:
            raise UnauthorizedError("刷新令牌已过期，请重新登录", code=ErrorCode.AUTH_TOKEN_EXPIRED)
        elif user is None or not user.is_active:
            raise UnauthorizedError("账号不可用，请重新登录", code=ErrorCode.AUTH_ACCOUNT_INACTIVE)
        else:
            row.revoked_at = now  # 轮换：旧令牌即刻失效
            new_raw = _issue_refresh(session, row.user_id, row.device_name, now)

    if replay:
        audit.record(
            "auth.refresh_replay",
            result="denied",
            actor_id=row.user_id,
            detail="已撤销令牌被再次使用，已撤销该用户全部会话",
        )
        raise UnauthorizedError(
            "检测到令牌重放，已注销全部会话，请重新登录",
            code=ErrorCode.AUTH_REFRESH_REPLAY,
        )

    return build_token_payload(user, new_raw)


def change_password(user_id: int, old_password: str, new_password: str) -> dict:
    """改密（权限矩阵 §2.1）：旧密码确认身份 → 换 Argon2id 哈希 → 清首登标记
    → **撤销该用户全部未撤销 refresh 会话**（改密即登出所有设备，必须重新登录）。

    旧 access token 由 ver 机制自动失效（password_hash 变 → ver 变 → 401）；
    这里主动撤销 refresh 行是为了不让旧 refresh 把会话无感续期回来。
    """
    now = now_utc()

    with session_scope() as session:
        user = session.get(User, user_id)
    if user is None or not user.is_active:  # 防御：authenticate 已拦，状态在请求间变化也兜住
        raise UnauthorizedError("账号不可用，请重新登录", code=ErrorCode.AUTH_ACCOUNT_INACTIVE)

    if not verify_password(old_password, user.password_hash):
        audit.record(
            "auth.change_password",
            result="denied",
            actor_id=user.id,
            actor_name=user.username,
            detail="旧密码校验失败",
        )
        raise UnauthorizedError("当前密码不正确", code=ErrorCode.AUTH_INVALID_CREDENTIALS)

    # 新密码细则（权限矩阵 §2.1）：与首位超管引导共用同一校验入口
    validate_password_strength(user.username, new_password)

    with session_scope() as session:
        session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                password_hash=hash_password(new_password),
                must_change_password=False,
                failed_count=0,
                locked_until=None,
            )
        )
        revoked = session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        ).rowcount

    audit.record(
        "auth.change_password",
        actor_id=user.id,
        actor_name=user.username,
        detail=f"已撤销 {revoked or 0} 个会话，需重新登录",
    )
    return {"changed": True, "relogin_required": True}


def logout(refresh_token: str) -> dict:
    """只撤销当前 refresh token（幂等）；绝不清理本地库与离线队列（需求 13 红线）。"""
    now = now_utc()
    revoked = False
    user_id = None

    with session_scope() as session:
        row = session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(refresh_token))
        ).scalar_one_or_none()
        if row is not None:
            user_id = row.user_id
            if row.revoked_at is None:
                row.revoked_at = now
                revoked = True

    if user_id is not None:
        audit.record(
            "auth.logout",
            actor_id=user_id,
            detail="已撤销当前会话" if revoked else "令牌已撤销（幂等重放）",
        )
    return {"revoked": revoked}
