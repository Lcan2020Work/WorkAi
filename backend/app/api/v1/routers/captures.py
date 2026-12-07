"""灵感/收件箱接口（M2-A，信息管理 §三.1 / §四）。

权限点 `capture:*`（权限矩阵 §四，member 起）。列表/详情按 `scope_owner_ids()`
过滤；范围外直访 → 403 ACL_DENIED + denied 审计（与 tasks 同口径）。

转任务 / 转资料是**跨实体动作**，只走 REST、不进同步协议（D-19）：
它们创建另一张表的行，离线模拟会与 outbox 合并语义冲突，前端离线置灰。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.info import service
from app.modules.info.schemas import (
    CaptureCreate,
    CaptureItem,
    CaptureListOut,
    CapturePatch,
    FileToTaskBody,
)
from app.schemas.common import ApiResponse, decode_cursor, page_ok

router = APIRouter(prefix="/captures", tags=["captures"])


@router.get("", response_model=CaptureListOut)
def list_captures(
    status: Optional[str] = Query(default=None, description="pending/filed/discarded"),
    kind: Optional[str] = Query(default=None, description="text/link"),
    q: Optional[str] = Query(default=None, description="内容/链接关键字"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("capture:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, next_cursor, total = service.list_captures(
        uow,
        scope_owner_ids(user),
        status=status,
        kind=kind,
        keyword=q,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("", response_model=CaptureItem, status_code=201)
def create_capture(
    payload: CaptureCreate,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_capture(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{capture_id}", response_model=CaptureItem)
def get_capture(
    capture_id: int,
    user: User = Depends(require("capture:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_capture(uow, scope_owner_ids(user), capture_id)
    except service.ForbiddenRead:
        deny(
            user,
            "capture:read",
            target_type="capture",
            target_id=capture_id,
            message="无权读取该灵感",
            detail="灵感所有人不在数据范围内",
        )
    return {"data": data, "meta": None}


@router.patch("/{capture_id}", response_model=CaptureItem)
def patch_capture(
    capture_id: int,
    payload: CapturePatch,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.update_capture(
        uow,
        user.id,
        capture_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{capture_id}", response_model=None)
def delete_capture(
    capture_id: int,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_capture(
        uow, user.id, capture_id, client_op_id=client_op_id, device_id=device_id
    )
    return {"data": None, "meta": None}


@router.post("/{capture_id}/discard", response_model=CaptureItem)
def discard_capture(
    capture_id: int,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    return {"data": service.discard_capture(uow, user.id, capture_id, device_id=device_id), "meta": None}


@router.post("/{capture_id}/file-to-task", response_model=ApiResponse[dict])
def file_to_task(
    capture_id: int,
    payload: Optional[FileToTaskBody] = None,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    """转任务：返回 `{capture, task}`（同事务两条 change_log）。"""
    body = payload.model_dump(exclude_unset=True) if payload else {}
    data = service.file_capture_to_task(
        uow, user.id, capture_id, body, actor_id=user.id, device_id=device_id
    )
    return {"data": data, "meta": None}


@router.post("/{capture_id}/file-to-material", response_model=ApiResponse[dict])
def file_to_material(
    capture_id: int,
    payload: Optional[FileToTaskBody] = None,
    user: User = Depends(require("capture:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    """转资料：返回 `{capture, material}`。"""
    body = payload.model_dump(exclude_unset=True) if payload else {}
    data = service.file_capture_to_material(uow, user.id, capture_id, body, device_id=device_id)
    return {"data": data, "meta": None}