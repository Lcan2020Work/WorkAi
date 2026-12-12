"""身份与组织：表先就位，真实登录在 M4 启用（ADR-007）。"""

import enum
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin


class Role(str, enum.Enum):
    MEMBER = "member"
    LEADER = "leader"
    BOSS = "boss"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"


class Visibility(str, enum.Enum):
    PRIVATE = "private"
    GROUP = "group"
    PUBLIC = "public"


# 角色 → 数据范围（组长/老板/管理员的可见边界，M4 在查询层落地）
DATA_SCOPE = {
    Role.MEMBER.value: "self",
    Role.LEADER.value: "group",
    Role.BOSS.value: "all",
    Role.ADMIN.value: "all",
    Role.SUPER_ADMIN.value: "all",
}


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64), default="", server_default=text("''"))
    email: Mapped[Optional[str]] = mapped_column(String(160))
    phone: Mapped[Optional[str]] = mapped_column(String(32))
    password_hash: Mapped[Optional[str]] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(
        String(24), default=Role.MEMBER.value, server_default=text("'member'"), index=True
    )
    job_title: Mapped[Optional[str]] = mapped_column(String(64))
    primary_group_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), index=True
    )
    avatar: Mapped[Optional[str]] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # 本地单用户占位账号：M0/M1 阶段数据都归属它，M4 换真实登录
    is_virtual: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # 登录安全（M4a，0006）：首登强制改密 / 连续失败计数 / 锁定截止（UTC naive）
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # 个人偏好（M4b-E，§七）：默认首屏 / 卡片排序 / 提醒时间的自由 JSON。
    # 与全局 app_settings 刻意分离——单机 KV 语义在被多人共享时会失控。
    ext: Mapped[Optional[Any]] = mapped_column(JSON)


class Group(Base, TimestampMixin):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    code: Mapped[Optional[str]] = mapped_column(String(32), unique=True)
    # TD-22：与 users.primary_group_id 构成 FK 环。use_alter + 显式命名让 PG 走
    # 「建表后 ALTER TABLE ADD CONSTRAINT」，建表顺序不再依赖环启发式且约束可精确
    # DROP；SQLite 不支持 ALTER ADD CONSTRAINT，方言会把该 FK 照常内联，行为不变。
    # 两侧行为由 tests/test_migrations.py 两条 TD-22 用例锁住。
    leader_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_groups_leader_id_users",
        )
    )
    description: Mapped[Optional[str]] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class GroupMember(Base, TimestampMixin):
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_group_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role_in_group: Mapped[str] = mapped_column(
        String(24), default=Role.MEMBER.value, server_default=text("'member'")
    )


class RefreshToken(Base, TimestampMixin):
    """refresh 令牌（M4a，0006）：只存 sha256，轮换 + 撤销见权限矩阵 §2.1。

    登出撤销当前行（revoked_at）；重放检测命中后撤销该用户全部未撤销行。
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    device_name: Mapped[Optional[str]] = mapped_column(String(120))


class AuditLog(Base, TimestampMixin):
    """审计：越权尝试、危险操作、本地文件打开动作都留痕。"""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    actor_name: Mapped[Optional[str]] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[Optional[str]] = mapped_column(String(32))
    target_id: Mapped[Optional[str]] = mapped_column(String(64))
    result: Mapped[str] = mapped_column(
        String(16), default="ok", server_default=text("'ok'")
    )  # ok / denied / error
    # 必须脱敏：不存正文、不存完整本地路径
    detail: Mapped[Optional[str]] = mapped_column(String(500))
    ip: Mapped[Optional[str]] = mapped_column(String(45))
