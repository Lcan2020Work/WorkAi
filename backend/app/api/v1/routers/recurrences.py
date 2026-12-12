"""重复日程接口（TD-37，信息管理 §三.3）。

系列真源 CRUD；规则变更即时物化展开未来 90 天 events occurrence 行
（滚动补齐由 `recurrence_topup` 作业兜底）。occurrence 的增改删走
`/events` 原有接口——它们就是普通事件行。

权限点沿用 task 族（与 /events 同口径）；本组接口不进同步协议
（D-19：跨表/批量动作离线置灰），无 client_uuid 回映射。
"""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.info import service
from app.modules.info.schemas import (
    RecurrenceCreate,
    RecurrenceItem,
    RecurrenceListOut,
    RecurrencePatch,
)
from app.schemas.common import decode_cursor, page_ok

router = APIRouter(prefix="/recurrences", tags=["recurrences"])


@router.get("", response_model=RecurrenceListOut)
def list_recurrences(
    q: Optional[str] = Query(default=None, description="标题/地点/备注关键字"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, next_cursor, total = service.list_recurrences(
        uow,
        scope_owner_ids(user),
        keyword=q,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("", response_model=RecurrenceItem, status_code=201)
def create_recurrence(
    payload: RecurrenceCreate,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_recurrence(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{recurrence_id}", response_model=RecurrenceItem)
def get_recurrence(
    recurrence_id: int,
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_recurrence(uow, scope_owner_ids(user), recurrence_id)
    except service.ForbiddenRead:
        deny(
            user,
            "task:read",
            target_type="recurrence",
            target_id=recurrence_id,
            message="无权读取该重复日程",
            detail="规则所有人不在数据范围内",
        )
        raise  # 不可达；deny 必抛 403
    return {"data": data, "meta": None}


@router.patch("/{recurrence_id}", response_model=RecurrenceItem)
def patch_recurrence(
    recurrence_id: int,
    payload: RecurrencePatch,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """改系列：未来 planned occurrence 重建（单条修改过的行会被重置，§十一明示）。"""
    data = service.update_recurrence(
        uow,
        user.id,
        recurrence_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{recurrence_id}", response_model=None)
def delete_recurrence(
    recurrence_id: int,
    mode: Literal["future", "all"] = Query(
        default="future", description="future=取消今天起的 planned 行；all=连历史一起删"
    ),
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_recurrence(
        uow,
        user.id,
        recurrence_id,
        mode=mode,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": None, "meta": None}