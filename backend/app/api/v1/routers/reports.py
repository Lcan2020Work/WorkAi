"""报告接口（M3-C，知识库与度量 §五 / 工作中心.md §八.1）。

- `POST /reports/generate`：聚合**自有**任务事实 + 同周期复盘 → Markdown，
  不落库（报告是事实的即时视图；复盘已存 reviews）；
- 命令型端点（依赖服务端聚合），与 `/reviews/generate` 同纪律：不走 sync 离线队列，
  前端离线时置灰；
- 权限：`review:write`（权限矩阵「写自有复盘 / 日报」）——数据只取 `user.id` 名下，
  不存在跨人读取。
"""

from fastapi import APIRouter, Depends

from app.core.deps import get_uow
from app.core.policies import require
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.growth import report_service
from app.modules.growth.schemas import ReportGenerate, ReportItem

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("/generate", response_model=ReportItem)
def generate_report(
    payload: ReportGenerate,
    user: User = Depends(require("review:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    data = report_service.generate_report(
        uow,
        user.id,
        payload.kind,
        payload.anchor,
    )
    return {"data": data, "meta": None}