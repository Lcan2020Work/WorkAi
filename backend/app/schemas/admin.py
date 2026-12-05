"""用户管理与 local 数据接管的请求/响应模型（M4a 第 4 步，权限矩阵 §3.4 / §2.4）。

管理面视图刻意不含 password_hash；临时密码只在建号 / 重置响应里出现一次。
"""

from datetime import datetime
from typing import Dict, Optional

from pydantic import BaseModel, Field


class UserAdminOut(BaseModel):
    """管理面用户卡片（脱敏：绝不含 password_hash）。"""

    id: int
    username: str
    display_name: str = ""
    role: str
    job_title: Optional[str] = None
    primary_group_id: Optional[int] = None
    is_active: bool = True
    is_virtual: bool = False
    must_change_password: bool = False
    failed_count: int = 0
    locked_until: Optional[datetime] = None
    last_login_at: Optional[datetime] = None


class UserCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=64, description="登录名（users.username，唯一）")
    display_name: Optional[str] = Field(default=None, max_length=64, description="缺省时回落为用户名")
    role: str = Field(
        default="member",
        max_length=24,
        description="member/leader/boss/admin/super_admin；admin 仅能授予前三类（§四 条件②）",
    )
    job_title: Optional[str] = Field(default=None, max_length=64)


class UserCreatedOut(BaseModel):
    """建号结果：initial_password 仅此一次明文展示，服务端只存 Argon2id 哈希。"""

    user: UserAdminOut
    initial_password: str


class ResetPasswordOut(BaseModel):
    user: UserAdminOut
    initial_password: str
    revoked_sessions: int = 0


class RoleAssignIn(BaseModel):
    role: str = Field(min_length=1, max_length=24)


class UserActionResult(BaseModel):
    """停用 / 启用 / 解锁的通用结果。"""

    user: UserAdminOut
    revoked_sessions: int = 0


class RoleAssignedOut(BaseModel):
    user: UserAdminOut


class AdoptLocalOut(BaseModel):
    """§2.4 接管结果：moved 为总迁移行数（审计 detail 用同一口径）。"""

    local_user_id: Optional[int] = None
    moved: int = 0
    tables: Dict[str, int] = Field(default_factory=dict)
