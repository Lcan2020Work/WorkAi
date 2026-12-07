"""经验素材接口（M3-A，知识库与度量 §三.5）。

`kind` 创建后不可改（换类 = 新建 + 归档旧行，D-22 同口径）；
`experience:*` 与 material 同纪律（个人资产），进 sync（§八）。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.growth import service
from app.modules.growth.schemas import (
    ExperienceCreate,
    ExperienceItem,
    ExperienceListOut,
    ExperiencePatch,
)
from app.modules.info.service import ForbiddenRead
from app.schemas.common import decode_cursor, page_ok

router = APIRouter(prefix="/experience", tags=["experience"])


@router.get("", response_model=ExperienceListOut)
def list_experience(
    kind: Optional[str] = Query(default=None, description="pitfall/trick/script/template/case"),
    status: Optional[str] = Query(default=None, description="active/archived"),
    q: Optional[str] = Query(default=None, description="标题/正文/标签关键字"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("experience:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, next_cursor, total = service.list_experience(
        uow,
        scope_owner_ids(user),
        kind=kind,
        status=status,
        keyword=q,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("", response_model=ExperienceItem, status_code=201)
def create_experience(
    payload: ExperienceCreate,
    user: User = Depends(require("experience:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_experience(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{experience_id}", response_model=ExperienceItem)
def get_experience(
    experience_id: int,
    user: User = Depends(require("experience:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_experience(uow, scope_owner_ids(user), experience_id)
    except ForbiddenRead:
        deny(
            user,
            "experience:read",
            target_type="experience",
            target_id=experience_id,
            message="无权读取该素材",
            detail="素材所有人不在数据范围内",
        )
    return {"data": data, "meta": None}


@router.patch("/{experience_id}", response_model=ExperienceItem)
def patch_experience(
    experience_id: int,
    payload: ExperiencePatch,
    user: User = Depends(require("experience:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.update_experience(
        uow,
        user.id,
        experience_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{experience_id}", response_model=None)
def delete_experience(
    experience_id: int,
    user: User = Depends(require("experience:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_experience(
        uow, user.id, experience_id, client_op_id=client_op_id, device_id=device_id
    )
    return {"data": None, "meta": None}