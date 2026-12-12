"""重复任务模板的物化触发点（TD-28/TD-32）。

旧实现把 `ensure_template_instances()` 挂在 `GET /stats/today` 上：**只读接口在写库**。
而且这不是「偶尔刷一下首屏」——桌面精灵每 60 秒就轮询一次该接口
（[PetApp.vue L116](../../../frontend/src/pet/PetApp.vue)），等于一天最多 1440 次
「在 GET 里试图写库」。

TD-32 起物化**直建 tasks**（旧 `log_entries` + 双写桥已退役）：每次实例走
`task_service.create_from_raw`，与路由/同步同一创建出口，照常写 `change_log`。
幂等判据是 `(owner, source='template', source_ref, work_date)`（见
`TaskRepository.exists_source_instance`），软删行也算已建——用户删掉的今日实例
不会因强制重跑复活。

本模块把物化收敛到**明确允许写的三个时机**：

1. 进程启动（`lifespan` 调 `run_today()`）——开机就能看到今天的重复任务；
2. 长驻进程跨日兜底（`keeper()` 定时协程）——服务器不重启也要在新的一天补上；
3. 显式 `POST /templates/run`（前端「立即生成」按钮）——用 `force=True`，
   既是手动入口，也是「还原旧备份后想立刻补齐今天」的逃生口。

已知边界：`_last_materialized` 只按本地日期记一次桩，**换库/恢复备份后不会自动重置**
（与 TD-11 同类的进程态问题）。后果仅是「今天少建一次」，重启或点一次「立即生成」即补上，
因此刻意不加缓存失效机制。测试要复跑必须调 `reset_state()`。
"""

import asyncio
import logging
from datetime import date
from typing import Optional

from app.core.deps import get_current_user_id
from app.db import repository as repo
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service

logger = logging.getLogger("workai.templates")

# 跨日兜底的轮询间隔（秒）。刻意不做成 Settings 项：新增一个设置键就得同步
# `.env.example`（`test_config_parity.py` 会盯住），而这个值没有让用户调的必要。
KEEPER_INTERVAL_SECONDS = 600

_last_materialized: Optional[str] = None


def reset_state() -> None:
    """清掉「今天已跑过」的桩（测试与换库后用；跨日不需要）。"""
    global _last_materialized
    _last_materialized = None


def _materialize() -> int:
    """按重复规则直建今日缺失的模板任务，返回新建条数。

    `templates` 仍是 legacy 表（无 owner 列），物化归属当前用户（单机=本机用户，
    与旧双写桥在启动路径上的取值同口径）。整批一个事务：中途失败全部回滚，
    由调用方决定是否重试。
    """
    today = date.today()
    weekday = today.weekday()
    owner_id = get_current_user_id()
    created = 0
    with UnitOfWork() as uow:
        for tpl in repo.list_templates():
            if not tpl["active"]:
                continue
            if tpl["recur"] == "weekly" and tpl["weekday"] != weekday:
                continue
            if uow.tasks.exists_source_instance(owner_id, "template", str(tpl["id"]), today):
                continue
            task_service.create_from_raw(
                uow,
                owner_id,
                {
                    "title": tpl["title"],
                    "status": tpl["type"] or "todo",
                    "priority": tpl["priority"] or "normal",
                    "project": tpl["project"] or "",
                    "work_date": today,
                    "source": "template",
                    "source_ref": str(tpl["id"]),
                },
            )
            created += 1
    return created


def run_today(force: bool = False) -> int:
    """生成今日缺失的模板任务，返回新建条数；同一天内重复调用只真正跑一次。

    `force=True` 忽略日期桩再跑一遍——`_materialize()` 本身按
    `(source, source_ref, work_date)` 幂等，所以强制只会多查一轮，不会造出重复任务。
    """
    global _last_materialized
    today = repo.today_str()
    if not force and _last_materialized == today:
        return 0
    created = _materialize()
    # 先跑成功再记桩：中途抛异常时不能留下「今天已经跑过」的假象，否则一次失败
    # 就把今天的重复任务永久吞掉（跨日桩本来是唯一的触发点）。
    _last_materialized = today
    if created:
        logger.info("模板物化：新建 %s 条（today=%s）", created, today)
    return created


async def keeper(interval: int = KEEPER_INTERVAL_SECONDS) -> None:
    """长驻进程的跨日兜底：只在日期变了（或本进程还没跑过）时才真正动手。"""
    while True:
        await asyncio.sleep(interval)
        try:
            run_today()
        except Exception:  # noqa: BLE001 —— 兜底任务不能因一次失败就静默退出
            logger.exception("每日模板物化失败，%s 秒后重试", interval)
