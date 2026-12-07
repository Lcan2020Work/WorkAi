"""提醒中心路由（M2-D，TD-07）：规则引擎 notify 落库后的读取与已读标记。

只做「可读 + 已读」，不做定时推送作业（信息管理 §八 口径）。
notifications 是本地 UI 状态，不进 change_log / 同步协议。
"""

from fastapi import APIRouter, Depends, Query

from app.core.deps import get_uow
from app.core.errors import NotFoundError
from app.core.policies import require
from app.db.models import User
from app.db.models.base import now_utc
from app.db.models.sync import Notification
from app.db.uow import UnitOfWork
from app.schemas.common import ApiResponse, ok
from app.schemas.notification import NotificationListOut, NotificationOut

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _visible(user: User):
    """user_id 为空 = 系统/规则引擎产生，对全部登录者可见。"""
    return (Notification.user_id == user.id) | (Notification.user_id.is_(None))


@router.get("", response_model=ApiResponse[NotificationListOut])
def list_notifications(
    limit: int = Query(default=20, ge=1, le=100),
    unread_only: bool = Query(default=False),
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    query = uow.session.query(Notification).filter(_visible(user))
    if unread_only:
        query = query.filter(Notification.read_at.is_(None))
    rows = query.order_by(Notification.id.desc()).limit(limit).all()
    unread = (
        uow.session.query(Notification)
        .filter(_visible(user), Notification.read_at.is_(None))
        .count()
    )
    return ok(
        NotificationListOut(
            items=[NotificationOut.model_validate(row) for row in rows], unread=unread
        )
    )


@router.post("/{notification_id}/read", response_model=ApiResponse[NotificationOut])
def mark_read(
    notification_id: int,
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    row = uow.session.get(Notification, notification_id)
    if row is None or row.user_id not in (None, user.id):
        raise NotFoundError("提醒不存在", code="NOTIFICATION_NOT_FOUND")
    if row.read_at is None:
        row.read_at = now_utc()
    return ok(NotificationOut.model_validate(row))


@router.post("/read-all", response_model=ApiResponse[dict])
def mark_all_read(
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    updated = (
        uow.session.query(Notification)
        .filter(_visible(user), Notification.read_at.is_(None))
        .update({Notification.read_at: now_utc()}, synchronize_session=False)
    )
    return ok({"updated": int(updated)})