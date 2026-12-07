"""全局搜索路由（M2-D）：/search 检索 + /search/reindex 全量重建。

状态：`search_index`（FTS5）是派生数据（D-20），不进 change_log / 同步协议；
重建幂等，任何登录用户可触发（只读源表，不放大数据面）。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.core.deps import get_uow
from app.core.policies import require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.schemas.common import ApiResponse, ok
from app.schemas.search import ReindexResult, SearchResultOut
from app.services import search_service

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=ApiResponse[SearchResultOut])
def search_all(
    q: str = Query(default="", description="关键词；空白/全符号 → 422 SEARCH_QUERY_REQUIRED"),
    types: Optional[str] = Query(default=None, description="逗号分隔：task,capture,material,file,review,document,experience"),
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    wanted = [t.strip() for t in (types or "").split(",") if t.strip()] or None
    return ok(search_service.search(uow, q, types=wanted, scope=scope_owner_ids(user)))


@router.post("/reindex", response_model=ApiResponse[ReindexResult])
def reindex(
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    """全量重建索引（幂等兜底）：legacy 双写桥等绕过服务层的写入靠它收敛。"""
    return ok(ReindexResult(counts=search_service.reindex_all(uow)))