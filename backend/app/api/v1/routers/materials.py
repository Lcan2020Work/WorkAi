"""资料库接口（M2-A，信息管理 §三.2）。

`kind` 创建后不可改（D-22）；文件类只存 `file_root_id + rel_path` 引用，
「打开/定位」由文件桥解析（M2-C），Web 形态置灰（D-17）。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.info import service
from app.modules.info.schemas import MaterialCreate, MaterialItem, MaterialListOut, MaterialPatch
from app.schemas.common import decode_cursor, page_ok

router = APIRouter(prefix="/materials", tags=["materials"])


@router.get("", response_model=MaterialListOut)
def list_materials(
    status: Optional[str] = Query(default=None, description="inbox/active/archived"),
    kind: Optional[str] = Query(default=None, description="link/file/note"),
    q: Optional[str] = Query(default=None, description="标题/正文/标签关键字"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("material:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, next_cursor, total = service.list_materials(
        uow,
        scope_owner_ids(user),
        status=status,
        kind=kind,
        keyword=q,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("", response_model=MaterialItem, status_code=201)
def create_material(
    payload: MaterialCreate,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_material(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{material_id}", response_model=MaterialItem)
def get_material(
    material_id: int,
    user: User = Depends(require("material:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_material(uow, scope_owner_ids(user), material_id)
    except service.ForbiddenRead:
        deny(
            user,
            "material:read",
            target_type="material",
            target_id=material_id,
            message="无权读取该资料",
            detail="资料所有人不在数据范围内",
        )
        raise  # 不可达；deny 必抛 403，仅为静态检查兜底
    return {"data": data, "meta": None}


@router.patch("/{material_id}", response_model=MaterialItem)
def patch_material(
    material_id: int,
    payload: MaterialPatch,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.update_material(
        uow,
        user.id,
        material_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{material_id}", response_model=None)
def delete_material(
    material_id: int,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_material(
        uow, user.id, material_id, client_op_id=client_op_id, device_id=device_id
    )
    return {"data": None, "meta": None}