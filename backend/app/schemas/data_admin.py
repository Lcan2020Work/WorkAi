"""数据管理 schema（M4b-D，AI助手与数据管理 §六）。

备份/恢复/导出导入/危险区/组管理/审计查看的请求与响应模型。
宽松字段（dict/Any）刻意保留：pending meta、storage 表行数、import 报告
都是「服务端自产、前端只读展示」的结构，逐字段建模只会增加漂移面。
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ── 备份 / 恢复（§6.1 / §6.2）────────────────────────────────────────────
class BackupOut(BaseModel):
    name: str
    size: int = 0
    modified_at: Optional[str] = None
    created_at: Optional[str] = None
    sha256: Optional[str] = None
    app_version: Optional[str] = None
    alembic_head: Optional[str] = None
    has_manifest: bool = False


class BackupListOut(BaseModel):
    items: List[BackupOut] = Field(default_factory=list)
    pending: Optional[Dict[str, Any]] = None


class RestoreOut(BaseModel):
    pending: bool
    restart_required: bool
    name: str
    alembic_head: Optional[str] = None


# ── 存储占用（§6.4）──────────────────────────────────────────────────────
class StorageOut(BaseModel):
    database: Dict[str, Any]
    tables: List[Dict[str, Any]] = Field(default_factory=list)
    backups: Dict[str, Any]


# ── 导出 / 导入（§6.3）──────────────────────────────────────────────────
class ImportOut(BaseModel):
    mode: str
    report: Dict[str, Any]
    totals: Dict[str, Any]


# ── 危险区（§6.5，仅 super_admin）───────────────────────────────────────
class DbResetIn(BaseModel):
    confirm: str = Field(default="", description="必须等于当前账号用户名")


class DbResetOut(BaseModel):
    cleared: Dict[str, int]
    kept: List[str]


class SecretRotateOut(BaseModel):
    rotated: bool
    revoked_refresh_tokens: int


class RegistrationToggleIn(BaseModel):
    enabled: bool


class RegistrationOut(BaseModel):
    registration_enabled: bool


# ── 组管理（§6.6）───────────────────────────────────────────────────────
class GroupCreateIn(BaseModel):
    name: str
    code: Optional[str] = None
    description: Optional[str] = None
    # §8.2 无环：允许先建空组，再 PATCH 互绑 leader
    leader_id: Optional[int] = None


class GroupPatchIn(BaseModel):
    name: Optional[str] = None
    code: Optional[str] = None
    description: Optional[str] = None
    leader_id: Optional[int] = None
    is_active: Optional[bool] = None


class GroupMembersIn(BaseModel):
    user_ids: List[int] = Field(default_factory=list)


class GroupMemberOut(BaseModel):
    user_id: int
    username: Optional[str] = None
    display_name: Optional[str] = None
    role_in_group: str = "member"


class GroupOut(BaseModel):
    id: int
    name: str
    code: Optional[str] = None
    description: Optional[str] = None
    is_active: bool = True
    leader_id: Optional[int] = None
    leader_name: Optional[str] = None
    member_count: int = 0
    members: List[GroupMemberOut] = Field(default_factory=list)


class GroupWrapOut(BaseModel):
    group: GroupOut


# ── 审计查看（§6.6）─────────────────────────────────────────────────────
class AuditItemOut(BaseModel):
    id: int
    actor_id: Optional[int] = None
    actor_name: Optional[str] = None
    action: str
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    result: str = "ok"
    detail: Optional[str] = None
    ip: Optional[str] = None
    created_at: Optional[str] = None


class AuditPageOut(BaseModel):
    items: List[AuditItemOut] = Field(default_factory=list)
    total: int = 0
    next_cursor: Optional[str] = None
    page_size: int = 50