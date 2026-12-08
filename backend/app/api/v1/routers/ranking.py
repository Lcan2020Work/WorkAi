"""评分卡接口（M3-F，知识库与度量 §七 / D-26 / TD-40）。

- `GET /ranking?period=week|month`：惰性重算**当周期**并 upsert 快照（幂等），
  返回分项分 + 权重 + 原始事实；`ranking.enabled=false` 时只回开关（§七）。
- `POST /ranking/recompute`：手动兜底重算（TD-40：历史快照不随当日数据自刷新）；
  当前实现与 GET 同路径，独立端点留给 M6 周期作业替换实现。
- 快照是派生数据：不进 change_log / sync（D-20 同纪律），可随时重算。
"""

from fastapi import APIRouter, Depends, Query

from app.core.deps import get_uow
from app.core.policies import require
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.growth import metrics_service
from app.modules.growth.schemas import RankingItem

router = APIRouter(prefix="/ranking", tags=["ranking"])


@router.get("", response_model=RankingItem)
def get_ranking(
    period: str = Query(default="week", pattern="^(week|month)$", description="week|month"),
    user: User = Depends(require("ranking:view")),
    uow: UnitOfWork = Depends(get_uow),
):
    data = metrics_service.get_ranking(uow, user.id, period)
    return {"data": data, "meta": None}


@router.post("/recompute", response_model=RankingItem)
def recompute_ranking(
    period: str = Query(default="week", pattern="^(week|month)$", description="week|month"),
    user: User = Depends(require("ranking:view")),
    uow: UnitOfWork = Depends(get_uow),
):
    data = metrics_service.get_ranking(uow, user.id, period)
    return {"data": data, "meta": None}