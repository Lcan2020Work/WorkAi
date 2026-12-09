"""鉴权原语（M4a，权限矩阵 §2.1）：Argon2id 密码哈希 + JWT HS256 签发/校验。

三个不变量：
1) 密码只存 Argon2id 哈希（argon2-cffi 默认参数即 RFC 9106 推荐），任何地方不存明文；
2) access token 是 JWT HS256，payload 固定 `{sub, role, ver, iat, exp}`——`ver` 是
   password_hash 的派生指纹：**改密后旧 token 在鉴权核对时立刻失效**（权限矩阵
   §2.1「ver 用于改密/降权后强制失效」）。降权/停用由鉴权依赖每次查库实时兜底，
   不依赖 ver；刻意不把 password_hash 本体放进客户端可见的 payload。
3) refresh token 是不透明随机串（不参与 JWT），服务端只存 sha256；轮换与重放检测
   在 services/auth_service.py。
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode, UnauthorizedError
from app.db.models import User
from app.db.models.setting import get_setting

ACCESS_ALGORITHM = "HS256"

# 默认参数即 RFC 9106 推荐档（m=64MiB / t=3 / p=4），单次校验 ~50ms，内网登录场景足够
_hasher = PasswordHasher()


def hash_password(raw: str) -> str:
    """唯一密码落库入口：改密 / 建用户都必须走这里。"""
    return _hasher.hash(raw)


def verify_password(raw: str, password_hash: Optional[str]) -> bool:
    """常数时间校验；空哈希（未设密码 / 虚拟用户）恒 False，绝不把异常抛给调用方。"""
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, raw)
    except (VerificationError, InvalidHashError):
        return False


def token_version(password_hash: Optional[str]) -> str:
    """JWT 的 `ver` 字段：password_hash 的 sha256 前 16 位。

    改密 → password_hash 变 → ver 变 → 该用户全部旧 access token 401；
    派生而非加列（0006 已定不建 token_version 列），改密无需额外的失效动作。
    """
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


def sha256_hex(raw: str) -> str:
    """refresh token 落库前的唯一摘要（refresh_tokens.token_hash 只存它）。"""
    return hashlib.sha256(raw.encode()).hexdigest()


def new_refresh_token() -> str:
    """不透明随机串：256 bit / URL-safe；客户端视作黑盒，服务端只认 sha256。"""
    return secrets.token_urlsafe(32)


# 初始密码字符集：剔除 0/O/1/l/I 等易混字符（管理员口头/誊抄转交场景），
# 保留大小写字母、数字与常见符号；12 位远超 pwd_min_len 默认 10 位。
_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789@#%^&*+-="


def generate_password(length: int = 12) -> str:
    """建用户 / 重置密码的初始口令（§2.1：随机 12 位、仅展示一次）。"""
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


def validate_password_strength(username: str, password: str) -> None:
    """新设密码的唯一校验入口（权限矩阵 §2.1）：最短 pwd_min_len、不得与用户名相同。

    改密（M-15）与首位超管引导共用，两处各写一份细则必然漂移；
    失败统一 422 AUTH_WEAK_PASSWORD（前端已有该码的展示路径）。
    """
    min_len = get_settings().pwd_min_len
    if len(password) < min_len:
        raise AppError(
            f"密码至少 {min_len} 位",
            code=ErrorCode.AUTH_WEAK_PASSWORD,
            http_status=422,
        )
    if password == username:
        raise AppError(
            "密码不能与用户名相同",
            code=ErrorCode.AUTH_WEAK_PASSWORD,
            http_status=422,
        )


def get_jwt_secret() -> str:
    """JWT 签名密钥的单一读取入口（M4b-D secret:rotate）。

    优先读 `app_settings['auth.jwt_secret']`（危险区轮换写入，轮换后立即生效）；
    空则回落 backend/.env 的 JWT_SECRET；库未初始化（首启 setup 前）时直接回落。
    """
    try:
        rotated = get_setting("auth.jwt_secret")
        if isinstance(rotated, str) and rotated:
            return rotated
    except Exception:  # 库未建表 / 不可读：回落环境配置，绝不能因配置层故障放行空密钥
        pass
    secret = get_settings().jwt_secret
    if not secret:
        # 空密钥签发的 token 谁都能伪造——宁可 500 报可行动错误，也不静默降级放行
        raise RuntimeError("启用登录必须配置 JWT_SECRET（backend/.env），当前为空")
    return secret


def create_access_token(user: User) -> str:
    """签发 access JWT；时间一律 UTC（库内口径，ADR-011）。"""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),  # PyJWT ≥2.10 要求 sub 为字符串
        "role": user.role,
        "ver": token_version(user.password_hash),
        "iat": now,
        "exp": now + timedelta(minutes=get_settings().access_token_ttl_min),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm=ACCESS_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """校验签名 + exp 并返回 payload。

    `algorithms` 显式白名单（只认 HS256）拒绝 alg=none / 算法混淆；
    任何失败都收敛为 401——对客户端不泄漏「签名错 / 过期 / 格式错」的细节差异。
    """
    try:
        return jwt.decode(
            token,
            get_jwt_secret(),
            algorithms=[ACCESS_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("登录已过期，请刷新或重新登录", code=ErrorCode.AUTH_TOKEN_EXPIRED) from None
    except jwt.InvalidTokenError:
        raise UnauthorizedError("登录凭据无效，请重新登录", code=ErrorCode.AUTH_TOKEN_INVALID) from None
