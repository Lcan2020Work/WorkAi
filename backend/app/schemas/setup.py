"""首位超级管理员引导的请求 / 响应模型（M4a，权限矩阵 §2.4）。"""

from typing import Optional

from pydantic import BaseModel, Field


class SetupStatusOut(BaseModel):
    """公开探测：开关 + 是否还需要创建首位超管（不暴露账号细节）。"""

    auth_enabled: bool
    needs_bootstrap: bool


class BootstrapRequest(BaseModel):
    """创建首位超级管理员：密码由本人设定（服务端不做临时口令流程）。"""

    username: str = Field(min_length=1, max_length=64, description="首位超管用户名")
    password: str = Field(min_length=1, max_length=128, description="明文密码，仅用于落 Argon2id 哈希")
    display_name: Optional[str] = Field(default=None, max_length=64)
    device_name: Optional[str] = Field(
        default=None, max_length=120, description="设备名，落 refresh_tokens.device_name"
    )
