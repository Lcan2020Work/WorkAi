"""知识库接口（M3-A，知识库与度量 §三.2 / §六）。

- 在线写（D-24：不进 sync，离线前端置灰）；每保存落一版，回滚 = 旧内容写回（再落一版）；
- 发布/撤销是领域动作（`publish`/`unpublish`），token_urlsafe(16) 不可枚举、可撤销；
- 匿名读走 `/pub/{token}`（public 路由，不挂鉴权）。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.growth import metrics_service, service
from app.modules.growth.schemas import (
    DocumentCreate,
    DocumentItem,
    DocumentListOut,
    DocumentMetaListOut,
    DocumentPatch,
    DocumentRollback,
    DocumentStatsItem,
    DocumentVersionListOut,
)
from app.modules.info.service import ForbiddenRead
from app.schemas.common import decode_cursor, page_ok

router = APIRouter(prefix="/kb", tags=["kb"])


@router.get("", response_model=DocumentListOut)
def list_documents(
    q: Optional[str] = Query(default=None, description="标题/正文/标签关键字"),
    status: Optional[str] = Query(default=None, description="draft/published/archived"),
    parent_id: Optional[int] = Query(default=None, description="按分类节点过滤"),
    root: bool = Query(default=False, description="只列根节点（与 parent_id 互斥，root 优先）"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    kwargs = {}
    if root:
        kwargs["parent_id"] = None
    elif parent_id is not None:
        kwargs["parent_id"] = parent_id
    items, next_cursor, total = service.list_documents(
        uow,
        scope_owner_ids(user),
        status=status,
        keyword=q,
        cursor=decode_cursor(cursor),
        size=size,
        **kwargs,
    )
    return page_ok(items, total, next_cursor, size)


@router.get("/tree", response_model=DocumentMetaListOut)
def document_tree(
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    items = service.document_tree(uow, scope_owner_ids(user))
    return page_ok(items, len(items), None, len(items) or 1)


@router.post("", response_model=DocumentItem, status_code=201)
def create_document(
    payload: DocumentCreate,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    data = service.create_document(
        uow, user.id, payload.model_dump(exclude_unset=True), device_id=device_id
    )
    return {"data": data, "meta": None}


@router.get("/{document_id}", response_model=DocumentItem)
def get_document(
    document_id: int,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_document(uow, scope_owner_ids(user), document_id)
    except ForbiddenRead:
        deny(
            user,
            "kb:write",
            target_type="document",
            target_id=document_id,
            message="无权读取该文档",
            detail="文档所有人不在数据范围内",
        )
    return {"data": data, "meta": None}


@router.patch("/{document_id}", response_model=DocumentItem)
def patch_document(
    document_id: int,
    payload: DocumentPatch,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    data = service.update_document(
        uow, user.id, document_id, payload.model_dump(exclude_unset=True), device_id=device_id
    )
    return {"data": data, "meta": None}


@router.delete("/{document_id}", response_model=None)
def delete_document(
    document_id: int,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    service.delete_document(uow, user.id, document_id, device_id=device_id)
    return {"data": None, "meta": None}


@router.post("/{document_id}/publish", response_model=DocumentItem)
def publish_document(
    document_id: int,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    data = service.publish_document(uow, user.id, document_id, device_id=device_id)
    return {"data": data, "meta": None}


@router.post("/{document_id}/unpublish", response_model=DocumentItem)
def unpublish_document(
    document_id: int,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    data = service.unpublish_document(uow, user.id, document_id, device_id=device_id)
    return {"data": data, "meta": None}


@router.get("/{document_id}/versions", response_model=DocumentVersionListOut)
def list_versions(
    document_id: int,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    items = service.list_document_versions(uow, user.id, document_id)
    return page_ok(items, len(items), None, len(items) or 1)


@router.post("/{document_id}/rollback", response_model=DocumentItem)
def rollback_document(
    document_id: int,
    payload: DocumentRollback,
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    data = service.rollback_document(
        uow, user.id, document_id, payload.version_no, device_id=device_id
    )
    return {"data": data, "meta": None}


@router.get("/stats/summary", response_model=DocumentStatsItem)
def document_stats_summary(
    user: User = Depends(require("kb:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    """个人计数卡（M3-F）：我的阅览 / 下载 / 分享 + Top 内容（终身口径）。"""
    data = metrics_service.content_stats(uow, user.id)
    return {"data": data, "meta": None}