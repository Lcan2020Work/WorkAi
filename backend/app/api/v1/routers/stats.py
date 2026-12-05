"""统计接口。"""

from fastapi import APIRouter

from app.db import repository as repo
from app.schemas.log import TodayStats, WeekStats

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/today", response_model=TodayStats)
def today_stats() -> dict:
    # TD-28：这里以前先调 `ensure_template_instances()` 再读——**只读接口在写库**。
    # 桌面精灵每 60 秒轮询一次本接口，等于每天最多 1440 次“GET 写库”；一旦有启用
    # 模板，还会经双写桥顺带产出 `tasks` + `change_log`，把刷首屏变成同步流量。
    # 物化已移到启动钩子 + 跨日兜底 + 显式 `POST /templates/run`（见
    # `app/services/template_runner.py`）。GET 必须保持无副作用，刷新多少次都不该
    # 改变库内容或游标。
    return repo.get_today_stats()


@router.get("/week", response_model=WeekStats)
def week_stats() -> dict:
    return repo.get_week_stats()
