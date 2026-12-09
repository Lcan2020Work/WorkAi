"""危险区动作（AI助手与数据管理 §6.5，M4b-D）：db:reset / secret:rotate / registration:toggle。

仅 super_admin 可达（路由层 `require` 已挡 admin → 403 + denied 审计）。三个动作的共同纪律：
- 审计写在业务事务之外（`audit_logs` 是 db:reset 的保留表，重置记录必须留下）；
- `db:reset` 两道硬闸：confirm 必须精确等于操作人 username（显式 400，对齐 M-11 原文），
  且当日必须已有一份 workai-* 备份（先有退路再动手）；
- 重置只清业务数据：users / refresh_tokens / audit_logs / app_settings 全部保留——重置后
  还能登录、还能查「谁重置过」、配置不丢。
"""

import logging
import secrets
from datetime import datetime
from typing import Optional

from sqlalchemy import delete, text, update

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError
from app.db.engine import session_scope
from app.db.models import RefreshToken, User
from app.db.models.base import now_utc
from app.db.models.setting import put_setting
from app.services import audit

logger = logging.getLogger("workai.danger")

# db:reset 的保留表（§6.5）：身份、会话、审计、配置——其余全部按表清空
RESET_KEEP_TABLES = frozenset({"users", "refresh_tokens", "audit_logs", "app_settings"})


def _today_backup_exists() -> bool:
    """当日是否已有系统备份（文件名 workai-<YYYYMMDD>-*）。"""
    directory = get_settings().backup_abspath
    if not directory.is_dir():
        return False
    stamp = datetime.now().strftime("%Y%m%d")
    return any(directory.glob(f"workai-{stamp}-*.db"))


def db_reset(
    confirm: str,
    *,
    actor: User,
    actor_name: Optional[str] = None,
) -> dict:
    """清空全部业务数据（§6.5）。confirm 与当日备份两道校验都在事务前完成。"""
    if (confirm or "").strip() != actor.username:
        # 显式 400：二次确认失败属于请求语义错误（M-11 断言 400，不能落成 422）
        raise AppError("确认失败：请输入当前账号用户名以确认重置", http_status=400)
    if not _today_backup_exists():
        raise ConflictError("今日尚无备份：请先在备份区创建一份备份，再执行重置")

    cleared: dict[str, int] = {}
    with session_scope() as session:
        from app.db.models import Base

        # 逆拓扑序（子表→父表）删除，绕开外键约束；保留表及其主键均不受影响
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in RESET_KEEP_TABLES:
                continue
            cleared[table.name] = session.execute(delete(table)).rowcount or 0
        # FTS5 派生表不在 SQLAlchemy metadata（0007 raw SQL 建）：不清会留脏索引
        has_index = session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_index'")
        ).first()
        if has_index:
            session.execute(text("DELETE FROM search_index"))

    audit.record(
        "db.reset",
        actor_id=actor.id,
        actor_name=actor_name or actor.display_name or actor.username,
        target_type="database",
        target_id="worklog_data.db",
        detail="cleared=" + ",".join(f"{name}:{rows}" for name, rows in sorted(cleared.items())),
    )
    logger.warning("db:reset 已执行：清空 %s 张业务表，保留 %s", len(cleared), sorted(RESET_KEEP_TABLES))
    return {"cleared": cleared, "kept": sorted(RESET_KEEP_TABLES)}


def rotate_secret(*, actor_id: Optional[int] = None, actor_name: Optional[str] = None) -> dict:
    """轮换 JWT 签名密钥并撤销全部 refresh token（§6.5：全员重新登录）。

    新密钥写入 app_settings['auth.jwt_secret']（security.get_jwt_secret 优先读取），
    轮换即刻生效：旧 access token 签名校验失败 → 401；refresh 全撤 → 无法续期。
    """
    put_setting("auth.jwt_secret", secrets.token_urlsafe(48))
    with session_scope() as session:
        revoked = session.execute(
            update(RefreshToken)
            .where(RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now_utc())
        ).rowcount or 0
    audit.record(
        "secret.rotate",
        actor_id=actor_id,
        actor_name=actor_name,
        target_type="setting",
        target_id="auth.jwt_secret",
        detail=f"revoked_refresh={revoked}",
    )
    logger.warning("JWT 密钥已轮换，撤销 refresh token %s 条", revoked)
    return {"rotated": True, "revoked_refresh_tokens": revoked}


def toggle_registration(
    enabled: bool,
    *,
    actor_id: Optional[int] = None,
    actor_name: Optional[str] = None,
) -> dict:
    """注册开关（§6.5）：写 app_settings['auth.registration_enabled']。"""
    put_setting("auth.registration_enabled", bool(enabled))
    audit.record(
        "registration.toggle",
        actor_id=actor_id,
        actor_name=actor_name,
        target_type="setting",
        target_id="auth.registration_enabled",
        detail=f"enabled={bool(enabled)}",
    )
    return {"registration_enabled": bool(enabled)}


def registration_enabled() -> bool:
    """注册开关当前值（默认关闭——内网工具默认不开放注册）。"""
    from app.db.models.setting import get_setting

    try:
        return bool(get_setting("auth.registration_enabled", False))
    except Exception:  # noqa: BLE001 —— 库未初始化时按默认关闭处理
        return False