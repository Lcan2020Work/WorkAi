"""单机设置接口（M3-F，知识库与度量 §3.6）。

- `GET /settings/ranking`：全员可读（`ranking:view`）——评分卡上要展示当前权重；
- `PUT /settings/ranking`：仅 admin+（`settings:*`）——权重合计必须 100，
  关闭（`enabled=false`）后 `/ranking` 不做计算、前端隐藏卡（§七）。
- app_settings 是配置语义：不进 change_log / sync（M4 多端时再评估）。
"""

from fastapi import APIRouter, Depends

from app.core.policies import require
from app.db.models import User
from app.modules.growth import metrics_service
from app.modules.growth.schemas import RankingSettingsItem, RankingSettingsPatch

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/ranking", response_model=RankingSettingsItem)
def get_ranking_settings(user: User = Depends(require("ranking:view"))):
    return {"data": metrics_service.get_settings(), "meta": None}


@router.put("/ranking", response_model=RankingSettingsItem)
def put_ranking_settings(
    payload: RankingSettingsPatch,
    user: User = Depends(require("settings:*")),
):
    data = metrics_service.update_settings(payload.weights, payload.enabled)
    return {"data": data, "meta": None}