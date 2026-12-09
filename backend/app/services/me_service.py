"""个人中心服务（M4b-E，AI助手与数据管理 §七/§十）。

- 档案：GET/PATCH /me/profile（PATCH 只落白名单字段，审计 profile.update）；
- 偏好：users.ext 三键（user_prefs 规范化；PUT 全量替换但保留 ext 其他键）；
- 用量：8 表本人行数切片（契约「不新造聚合」——就是 COUNT）；
- AI provider：读 .env 真值 + 掩码（网页不写 key，D-18）；
- 提醒时段：notify_schedule 单一真源的读写入口（PUT 审计 settings.notify）。

事务纪律与 auth_service 一致：业务 with session_scope() 提交之后才写审计
（audit.record 自开连接，嵌套进写事务会碰 SQLite 写锁）。
"""

from typing import Any, Dict

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.db.engine import session_scope
from app.db.models import (
    Capture,
    Document,
    Event,
    Experience,
    Group,
    Material,
    Review,
    Task,
    TimeEntry,
    User,
)
from app.services import audit, notify_schedule, user_prefs

# PATCH /me/profile 的自助字段白名单（ProfilePatch 已先行 forbid 其他键）
PROFILE_FIELDS = ("display_name", "email", "phone", "job_title", "avatar")

# 「我的用量」行数切片：语义 = 本人 owner_id 名下行数（§七 复用口径）
USAGE_MODELS = (
    ("tasks", Task),
    ("time_entries", TimeEntry),
    ("captures", Capture),
    ("materials", Material),
    ("events", Event),
    ("reviews", Review),
    ("documents", Document),
    ("experiences", Experience),
)


def _user_or_404(session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("用户不存在")
    return user


def _profile_dict(user: User, group_name: str) -> Dict[str, Any]:
    return {
        "id": int(user.id),
        "username": user.username,
        "display_name": user.display_name or "",
        "email": user.email,
        "phone": user.phone,
        "job_title": user.job_title,
        "avatar": user.avatar,
        "role": user.role,
        "primary_group_id": user.primary_group_id,
        "primary_group_name": group_name,
        "last_login_at": user.last_login_at,
    }


def get_profile(user_id: int) -> Dict[str, Any]:
    with session_scope() as session:
        user = _user_or_404(session, user_id)
        group_name = ""
        if user.primary_group_id is not None:
            group = session.get(Group, user.primary_group_id)
            group_name = group.name if group is not None else ""
    # session_scope 是 expire_on_commit=False：detached 后列仍可读
    return _profile_dict(user, group_name)


def update_profile(user_id: int, patch: Dict[str, Any], actor: User) -> Dict[str, Any]:
    """PATCH 白名单落库；只有实际变更字段才写 profile.update 审计。"""
    fields = {key: patch[key] for key in PROFILE_FIELDS if key in patch}
    with session_scope() as session:
        user = _user_or_404(session, user_id)
        for key, value in fields.items():
            setattr(user, key, value)
    if fields:
        audit.record(
            "profile.update",
            actor_id=actor.id,
            actor_name=actor.username,
            target_type="user",
            target_id=user_id,
            detail=f"字段：{'、'.join(sorted(fields))}",
        )
    return get_profile(user_id)


def get_preferences(user_id: int) -> Dict[str, Any]:
    with session_scope() as session:
        user = _user_or_404(session, user_id)
        raw = user.ext
    return user_prefs.normalize(raw)


def put_preferences(user_id: int, prefs: Dict[str, Any], actor: User) -> Dict[str, Any]:
    """全量替换三键；ext 里未来可能存在的其他键合并保留（不整体丢弃）。"""
    data = user_prefs.normalize(prefs)
    with session_scope() as session:
        user = _user_or_404(session, user_id)
        merged = dict(user.ext) if isinstance(user.ext, dict) else {}
        merged.update(data)
        user.ext = merged  # JSON 列必须整列重赋值才触发变更检测
    audit.record(
        "profile.update",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="user",
        target_id=user_id,
        detail="偏好：default_page/card_order/reminder_time",
    )
    return data


def usage_counts(user_id: int) -> Dict[str, int]:
    with session_scope() as session:
        return {
            key: int(
                session.execute(
                    select(func.count()).select_from(model).where(model.owner_id == user_id)
                ).scalar_one()
            )
            for key, model in USAGE_MODELS
        }


def ai_provider() -> Dict[str, Any]:
    """AI provider 只读面（D-18：网页不写 key；掩码只露尾 4 位）。"""
    settings = get_settings()
    key = settings.openai_api_key or ""
    masked = f"****{key[-4:]}" if len(key) >= 8 else ("****" if key else "")
    return {
        "configured": bool(key),
        "base_url": settings.openai_base_url,
        "model": settings.openai_model,
        "key_masked": masked,
    }


def get_notify_schedule() -> Dict[str, str]:
    return notify_schedule.read()


def put_notify_schedule(payload: Dict[str, str], actor: User) -> Dict[str, str]:
    before = notify_schedule.read()
    data = notify_schedule.write(payload)
    audit.record(
        "settings.notify",
        actor_id=actor.id,
        actor_name=actor.username,
        detail=(
            f"overdue_at {before['overdue_at']}→{data['overdue_at']}；"
            f"review_reminder_at {before['review_reminder_at']}→{data['review_reminder_at']}"
        ),
    )
    return data