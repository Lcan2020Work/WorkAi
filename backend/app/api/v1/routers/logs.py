"""legacy 工作记录只读接口（TD-32 退役后只剩列表读取）。

写路由（POST/PATCH/DELETE、计时、专注、子任务）已全部退役：任务实体的读写
一律走 `/tasks`（连同规则引擎与同步变更流）。这里保留 GET 只为历史数据回看
与旧客户端降级兼容——`log_bridge` 退役后 `log_entries` 是冻结的只读快照，
不再产生新行。
"""

from typing import Optional

from fastapi import APIRouter, Query

from app.db import repository as repo
from app.schemas.log import LogOut, LogType

router = APIRouter(prefix="/logs", tags=["logs"])


@router.get("", response_model=list[LogOut])
def list_logs(
    date: Optional[str] = Query(default=None, description="按日期过滤，如 2026-01-01"),
    type: Optional[LogType] = Query(default=None, description="按状态过滤"),
    project: Optional[str] = Query(default=None, description="按项目模糊过滤"),
    tag: Optional[str] = Query(default=None, description="按标签过滤"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[dict]:
    return repo.list_logs(
        date_filter=date,
        type_filter=type,
        project=project,
        tag=tag,
        limit=limit,
        offset=offset,
    )