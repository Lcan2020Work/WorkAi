"""登录 / 刷新 / 登出的请求与响应模型（M4a，权限矩阵 §2.1）。"""
from typing import Optional

from pydantic import BaseModel, Field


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


class AuthUserInfo(BaseModel):
    id: int
    username: str
    display_name: str = ""
    role: str
    must_change_password: bool


class TokenPayload(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="access token 有效期（秒）")
    user: AuthUserInfo