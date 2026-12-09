"""复盘接口（M3-A，知识库与度量 §三.1 / §四）。

- `private` 正文仅作者可读（SECURITY §三 / M-06）：列表对非作者置空正文，
  单条读非作者 private → 403（denied 审计）；
- 月报惰性预生成（D-23）：`GET /reviews?kind=monthly` 读当月时兜底补草稿；
- 写操作走 sync 协议（§八），HTTP 端点同服务层（幂等头一致）。
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import deny, has_permission, require, require_any, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.growth import review_flow, service
from app.modules.growth.schemas import (
    ReviewCommentCreate,
    ReviewCommentItem,
    ReviewCommentListOut,
    ReviewCreate,
    ReviewGenerate,
    ReviewItem,
    ReviewListOut,
    ReviewPatch,
    ReviewStatusPatch,
)
from app.modules.info.service import ForbiddenRead
from app.schemas.common import decode_cursor, page_ok

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.get("", response_model=ReviewListOut)
def list_reviews(
    kind: Optional[str] = Query(default=None, description="daily/weekly/monthly"),
    date_from: Optional[date] = Query(default=None, description="period_start 下界（含）"),
    date_to: Optional[date] = Query(default=None, description="period_start 上界（含）"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    # 读入口：作者凭 review:write、监督者凭 review:read(fact)；正文由服务层 private 规则过滤
    user: User = Depends(require_any("review:write", "review:read(fact)")),
    uow: UnitOfWork = Depends(get_uow),
):
    # 月报惰性预生成（D-23）：仅对「复盘作者」生效——boss 等监督角色读列表不产生私人草稿
    if kind == "monthly" and has_permission(user, "review:write"):
        service.ensure_monthly_draft(uow, user.id)
    items, next_cursor, total = service.list_reviews(
        uow,
        scope_owner_ids(user),
        user.id,
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("/generate", response_model=ReviewItem)
def generate_draft(
    payload: ReviewGenerate,
    user: User = Depends(require("review:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.generate_draft(
        uow,
        user.id,
        payload.kind,
        payload.period_start,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.post("", response_model=ReviewItem, status_code=201)
def create_review(
    payload: ReviewCreate,
    user: User = Depends(require("review:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.create_review(
        uow,
        user.id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.get("/{review_id}", response_model=ReviewItem)
def get_review(
    review_id: int,
    user: User = Depends(require_any("review:write", "review:read(fact)")),
    uow: UnitOfWork = Depends(get_uow),
):
    try:
        data = service.get_review(uow, scope_owner_ids(user), user.id, review_id)
    except ForbiddenRead:
        deny(
            user,
            "review:read(body)",
            target_type="review",
            target_id=review_id,
            message="无权读取该复盘正文",
            detail="private 复盘正文仅作者可读（SECURITY §三 / M-06）",
        )
    return {"data": data, "meta": None}


@router.patch("/{review_id}", response_model=ReviewItem)
def patch_review(
    review_id: int,
    payload: ReviewPatch,
    user: User = Depends(require("review:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = service.update_review(
        uow,
        user.id,
        review_id,
        payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{review_id}", response_model=None)
def delete_review(
    review_id: int,
    user: User = Depends(require("review:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    service.delete_review(
        uow, user.id, review_id, client_op_id=client_op_id, device_id=device_id
    )
    return {"data": None, "meta": None}


# ── 周报提交 / 已阅 / 批注（M4b-C，AI助手与数据管理 §5.2 / D-33）────────
@router.post("/{review_id}/submit", response_model=ReviewItem)
def submit_review(
    review_id: int,
    user: User = Depends(require("report:submit")),
    uow: UnitOfWork = Depends(get_uow),
):
    """作者提交周报/月报（final → submitted）：强制 team 可见 + 通知组长。"""
    try:
        data = review_flow.submit_review(uow, user.id, review_id)
    except ForbiddenRead:
        deny(
            user,
            "report:submit",
            target_type="review",
            target_id=review_id,
            message="只能提交自己的周报",
            detail="提交入口仅限复盘作者本人",
        )
    return {"data": data, "meta": None}


@router.patch("/{review_id}/status", response_model=ReviewItem)
def patch_review_status(
    review_id: int,
    payload: ReviewStatusPatch,
    user: User = Depends(require("report:review(group)")),
    uow: UnitOfWork = Depends(get_uow),
):
    """组长标记已阅：仅 submitted → reviewed（幂等，§5.2）。"""
    try:
        data = review_flow.mark_reviewed(uow, user, scope_owner_ids(user), review_id)
    except ForbiddenRead:
        deny(
            user,
            "report:review(group)",
            target_type="review",
            target_id=review_id,
            message="无权审阅该周报",
            detail="目标作者不在可审阅的数据范围内",
        )
    return {"data": data, "meta": None}


@router.get("/{review_id}/comments", response_model=ReviewCommentListOut)
def list_report_comments(
    review_id: int,
    user: User = Depends(
        require_any("review:write", "report:review(group)", "report:read(all)")
    ),
    uow: UnitOfWork = Depends(get_uow),
):
    """线性批注流（作者 / 组内监督者 / 全局只读；正文前提 visibility='team'）。"""
    try:
        data = review_flow.list_comments(uow, user, scope_owner_ids(user), review_id)
    except ForbiddenRead:
        deny(
            user,
            "report:read(body)",
            target_type="review",
            target_id=review_id,
            message="无权查看该周报批注",
            detail="批注仅对已提交周报的组内监督者与作者开放",
        )
    return {"data": data, "meta": None}


@router.post("/{review_id}/comments", response_model=ReviewCommentItem, status_code=201)
def add_report_comment(
    review_id: int,
    payload: ReviewCommentCreate,
    user: User = Depends(require("report:review(group)")),
    uow: UnitOfWork = Depends(get_uow),
):
    """落批注 + 通知作者；首条批注把状态置 reviewed（§5.2）。"""
    try:
        data = review_flow.add_comment(
            uow, user, scope_owner_ids(user), review_id, payload.body
        )
    except ForbiddenRead:
        deny(
            user,
            "report:review(group)",
            target_type="review",
            target_id=review_id,
            message="无权批注该周报",
            detail="目标作者不在可批注的数据范围内",
        )
    return {"data": data, "meta": None}