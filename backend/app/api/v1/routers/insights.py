"""组长 / BOSS 看板接口（M4b-C，AI助手与数据管理 §5.1）。

路由只做接线：范围算法走 `scope_owner_ids`（权限矩阵 §2.2 唯一实现），
口径在 `insight_service`（复用 /overview 谓词，不另立聚合 SQL）。
member 无 insight:* → require_any 拒绝并落 denied 审计。
"""

from fastapi import APIRouter, Depends

from app.core.deps import get_uow
from app.core.policies import require_any, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.schemas.insights import InsightMembersOut
from app.services.insight_service import build_members_today

router = APIRouter(prefix="/insights", tags=["insights"])


@router.get("/members/today", response_model=InsightMembersOut)
def members_today(
    user: User = Depends(require_any("insight:view(group)", "insight:view(all)")),
    uow: UnitOfWork = Depends(get_uow),
):
    members, note = build_members_today(uow, user, scope_owner_ids(user))
    return {"data": members, "meta": {"note": note} if note else None}