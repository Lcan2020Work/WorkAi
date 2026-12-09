"""单机设置接口（M3-F / M4b-E，知识库与度量 §3.6、AI助手与数据管理 §七）。

- `GET /settings/ranking`：全员可读（`ranking:view`）——评分卡上要展示当前权重；
- `PUT /settings/ranking`：仅 admin+（`settings:*`）——权重合计必须 100，
  关闭（`enabled=false`）后 `/ranking` 不做计算、前端隐藏卡（§七）。
- `GET /settings/ai`（M4b-E）：AI provider 只读掩码（`settings:read`）——真值来自
  `.env`，网页不写 key（D-18）；无 PATCH 路由。
- `GET/PUT /settings/notify`（M4b-E）：日常作业到点时刻（`settings:read` /
  `settings:*`），PUT 写审计 `settings.notify`；与 jobs.run_due 同源
  （app/services/notify_schedule.py）。
- app_settings 是配置语义：不进 change_log / sync（M4 多端时再评估）。
"""

from fastapi import APIRouter, Depends

from app.core.policies import require
from app.db.models import User
from app.modules.growth import metrics_service
from app.modules.growth.schemas import RankingSettingsItem, RankingSettingsPatch
from app.schemas.me import AiProviderItem, NotifyScheduleIn, NotifyScheduleItem
from app.services import me_service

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


@router.get("/ai", response_model=AiProviderItem)
def get_ai_provider(user: User = Depends(require("settings:read"))):
    return {"data": me_service.ai_provider(), "meta": None}


@router.get("/notify", response_model=NotifyScheduleItem)
def get_notify_schedule(user: User = Depends(require("settings:read"))):
    return {"data": me_service.get_notify_schedule(), "meta": None}


@router.put("/notify", response_model=NotifyScheduleItem)
def put_notify_schedule(
    payload: NotifyScheduleIn,
    user: User = Depends(require("settings:*")),
):
    data = me_service.put_notify_schedule(payload.model_dump(), user)
    return {"data": data, "meta": None}