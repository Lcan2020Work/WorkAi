"""首屏聚合接口（工作中心.md §三 / §四）。

路由只做接线：不写 SQL、不算口径（§七「只装配不写 SQL」）。所有数字来自
`overview_service` → `TaskRepository` / `ProjectRepository`。

为什么一个接口而不是每卡一个：需求 4 把总览定为默认首屏，逐卡请求 = 一次打开 9 个
并发请求，而且各请求跨越的写入时点不同，卡片之间**天然对不上账**——「今日完成 3 条」
和「本周完成率 40%」来自两个不同的世界。一致性由「同一事务的同一份数据」保证。
"""

from fastapi import APIRouter, Depends, Query

from app.core.deps import get_current_user_id, get_uow
from app.db.uow import UnitOfWork
from app.schemas.common import ApiResponse
from app.schemas.overview import OverviewPayload
from app.services.overview_service import build_overview

router = APIRouter(prefix="/overview", tags=["overview"])


@router.get("", response_model=ApiResponse[OverviewPayload])
def get_overview(
    top_n: int = Query(
        default=10,
        ge=1,
        le=50,
        description="待办/已完成卡 items 的条数上限；**不影响 count**（count 永远是全量）",
    ),
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """九张卡一个快照。

    - `top_n` 只截 items，不截 count：卡片角标必须是「共 12 条」而不是「本页 10 条」，
      否则它就成了第二个分页语义（§五.5 的 total 教训）。上限 50 是防止首屏被用来
      一次性拖全量。
    - **中途不得 commit/rollback**：`get_uow` 一个请求一个会话，`meta.snapshot_cursor`
      取的就是这个事务内的 `MAX(change_log.id)`；若装配过程中提交过一次，后面的卡就会
      看到更新的数据，「单事务快照」（§五.2）当场失效。逐卡降级因此走 SAVEPOINT。
    - 单卡异常不外溢成空屏：返回该卡 `available:false` + `OVERVIEW_CARD_UNAVAILABLE`，
      HTTP 仍 200（§三 规则 2）。但 `meta` 装配失败仍会 500——那不是“一张卡坏了”，
      是整个快照的基准时刻都不可信，给半截数据比报错更坑。
    """
    return {"data": build_overview(uow, owner_id, top_n=top_n), "meta": None}
