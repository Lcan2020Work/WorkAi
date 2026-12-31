"""同步接口：push（批量应用离线操作）+ pull（增量变更流）+ 冲突可见性与销账。

协议约定（ADR-004 / DOMAIN-MODEL §五）：
  - push 逐条独立事务，返回每条的 applied/duplicate/conflict/failed，绝不整批 4xx；
  - 客户端可以安全重发整批（client_op_id 幂等），因此断网/崩溃后不需要「猜」哪些已生效；
  - pull 以 change_log.id 为游标，单调不回退。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query, Request

from app.core.deps import get_current_user_id, get_uow
from app.db.uow import UnitOfWork
from app.schemas.common import ApiResponse, ok
from app.shared.sync.schemas import PushRequest, PushResult, ResolveRequest, SyncState
from app.shared.sync import service as sync_service

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/push", response_model=ApiResponse[PushResult])
async def push_ops(
    payload: PushRequest,
    request: Request,
    owner_id: int = Depends(get_current_user_id),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    """把前端 outbox 里积压的离线操作推给服务端。

    这里刻意不注入 get_uow：批量操作是逐条提交的，共用一个请求级事务会把
    「已经落库的结果」挂在一个还没结束的读事务上，白占 SQLite 连接。
    """
    result = sync_service.push_ops(
        payload.ops,
        owner_id,
        device_id or payload.device_id,
        user_agent=request.headers.get("user-agent"),
    )
    return {"data": result, "meta": None}


@router.get("/state", response_model=ApiResponse[SyncState])
def get_state(
    request: Request,
    owner_id: int = Depends(get_current_user_id),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    uow: UnitOfWork = Depends(get_uow),
):
    """同步前导状态：服务端游标 / 压缩水位 min_cursor / 未决冲突 / 本设备登记（M5-E）。"""
    return ok(
        sync_service.sync_state(
            uow,
            owner_id,
            device_key=device_id,
            user_agent=request.headers.get("user-agent"),
        )
    )


@router.get("/changes")
def get_changes(
    since: int = Query(default=0, ge=0, description="上次收到的游标，首次传 0"),
    limit: Optional[int] = Query(default=None, ge=1, le=2000),
    entities: Optional[str] = Query(default=None, description="逗号分隔的 entity_type 过滤"),
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    types = [e.strip() for e in entities.split(",") if e.strip()] if entities else None
    return ok(sync_service.pull_changes(uow, since, limit, types, owner_id))


@router.get("/conflicts")
def get_conflicts(
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    return ok(sync_service.conflict_summary(uow, owner_id))


@router.get("/conflicts/{conflict_id}")
def get_conflict(
    conflict_id: int,
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """单条冲突详情（带两端内容），字段级 diff 的数据源（B6 / §四.12）。"""
    return ok(sync_service.conflict_detail(uow, conflict_id, owner_id))


@router.post("/conflicts/{conflict_id}/resolve")
def resolve_conflict(
    conflict_id: int,
    payload: ResolveRequest,
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """冲突销账。**只记决定，不改实体** —— 实体落定由客户端配套的 push 完成（§四.12 红线）。"""
    return ok(sync_service.resolve_conflict(uow, conflict_id, payload.resolution, owner_id))
