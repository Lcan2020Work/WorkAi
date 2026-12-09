"""登录 / 刷新 / 登出的请求与响应模型（M4a，权限矩阵 §2.1）。"""

from typing import Optional

from pydantic import BaseModel, Field


class AuthModeOut(BaseModel):
    """登录开关公开探测（前端守卫唯一判据）：只暴露布尔值，不泄露账号信息。"""

    auth_enabled: bool


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64, description="登录用户名（users.username）")
    password: str = Field(min_length=1, max_length=128, description="明文密码，仅用于本次校验")
    device_name: Optional[str] = Field(
        default=None, max_length=120, description="设备名，落 refresh_tokens.device_name"
    )


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(RefreshRequest):
    """登出只凭 refresh token——access 过期后也必须能退得出去。"""


class ChangePasswordRequest(BaseModel):
    """改密：旧密码确认身份 + 新密码（长度/与用户名相同的细则在 service 层校验，
    那里才是 pwd_min_len 配置真源的消费点）。"""

    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class ChangePasswordResult(BaseModel):
    changed: bool = True
    relogin_required: bool = True


class AuthUserInfo(BaseModel):
    id: int
    username: str
    display_name: str = ""
    role: str
    must_change_password: bool
    # M4b-E：登录即带个人偏好（users.ext 三键白名单；前端据此直达默认首屏）
    preferences: dict = Field(default_factory=dict)
    # M4b-F 走查补充：权限点原样集（ROLE_PERMISSIONS，含 `x:*` 通配），前端 can() 据此
    # 预防性渲染（隐藏无权限卡片与请求）；后端 require 仍是唯一安全边界。
    permissions: list[str] = Field(default_factory=list)


class TokenPayload(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="access token 有效期（秒）")
    user: AuthUserInfo
