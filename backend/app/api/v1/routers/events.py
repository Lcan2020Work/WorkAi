"""日程接口（M2-A，信息管理 §三.3）。

权限点沿用 task 族（日程与任务同属「我的工作」；权限矩阵未单列 event 域，
不发明新权限点）。`date` 参数是**本地日历日**，服务层经 clock.py 换算成
UTC 半开区间 `[day_start_utc, day_end_utc)`；跨天事件在相邻两天都出现。
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.info import service
from app.modules.info.schemas import EventCreate, EventItem, EventListOut, EventPatch
from app.schemas.common import page_ok

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=EventListOut)
def list_events(
    date_: Optional[date] = Query(default=None, alias="date", description="本地日历日 YYYY-MM-DD"),
    date_from: Optional[date] = Query(default=None, description="起始日（含）"),
    date_to: Optional[date] = Query(default=None, description="截止日（含）"),
    status: Optional[str] = Query(default=None, description="planned/done/canceled"),
    q: Optional[str] = Query(default=None, description="标题/地点/备注关键字"),
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, total = service.list_events(
        uow,
        scope_owner_ids(user),
        day=date_,
        date_from=date_from,
        date_to=date_to,
        status=status,
        keyword=q,
        limit=limit,
    )
    # 时间轴不分页（单日/单周是有限集合）：total == 条数，锚点断言有明确来源
    return page_ok(items, total, None, limit)


@router.post("", response_model=EventItem, status_code=201)
def create_event(
    payload: EventCreate,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_event(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{event_id}", response_model=EventItem)
def get_event(
    event_id: int,
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_event(uow, scope_owner_ids(user), event_id)
    except service.ForbiddenRead:
        deny(
            user,
            "task:read",
            target_type="event",
            target_id=event_id,
            message="无权读取该日程",
            detail="日程所有人不在数据范围内",
        )
        raise  # 不可达；deny 必抛 403
    return {"data": data, "meta": None}


@router.patch("/{event_id}", response_model=EventItem)
def patch_event(
    event_id: int,
    payload: EventPatch,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.update_event(
        uow,
        user.id,
        event_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{event_id}", response_model=None)
def delete_event(
    event_id: int,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_event(uow, user.id, event_id, client_op_id=client_op_id, device_id=device_id)
    return {"data": None, "meta": None}