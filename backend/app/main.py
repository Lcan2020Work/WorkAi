"""WorkAi 后端服务入口。"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.db import repository as repo
from app.db.engine import db_ready, init_models
from app.services import jobs, template_runner

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
)

settings = get_settings()
logger = logging.getLogger("workai.startup")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # M4b-D（§6.2）：待应用的恢复必须最先跑——先换库文件，再建表/自愈/物化。
    # 钩子内部自带回退与审计，任何失败都不阻挡启动。
    try:
        from app.services.backup_service import apply_pending_restore

        restored = apply_pending_restore()
        if restored.get("applied"):
            logger.warning(
                "启动恢复已应用：%s（pre-restore=%s）",
                restored.get("name"),
                restored.get("pre_restore_backup"),
            )
        elif restored.get("error"):
            logger.error("启动恢复失败（已回退）：%s", restored.get("error"))
    except Exception:  # noqa: BLE001 —— 恢复钩子再坏也不能挡住服务启动
        logger.exception("启动恢复钩子异常")
    # 顺序：旧表 DDL（过渡期）→ 新模型建表 → 双写桥自愈 → 模板物化 → 就绪
    repo.init_db()
    init_models()
    # 只补结构性漂移（有 log 没 task / log 已删但桥还在），毫秒级；
    # 内容级全量比对慢，留给 scripts/bridge_logs.py --reconcile 显式跑。
    try:
        from app.services.log_bridge import resync_links

        fixed = resync_links()
        if fixed["created"] or fixed["deleted"]:
            logger.info("双写桥自愈：补桥 %s 条、墓碑 %s 条", fixed["created"], fixed["deleted"])
    except Exception:  # noqa: BLE001 —— 自愈失败不能挡住启动
        logger.exception("双写桥自愈失败，请稍后跑 scripts/bridge_logs.py --all")
    # TD-28：模板物化从 `GET /stats/today` 移到这里——开机就能看到今天的重复任务。
    # 另挂一个跨日兜底协程：本地服务常常几天不重启，只靠启动钩子会停在「开机那天」。
    try:
        template_runner.run_today()
    except Exception:  # noqa: BLE001 —— 物化失败同样不能挡住启动，还有手动入口可用
        logger.exception("启动模板物化失败，可在设置页点「立即生成」或重启服务")
    # 不管刚才那次成没成都要挂兜底：失败时 `run_today` 不会留下当日桩，
    # 下一个 tick（默认 10 分钟）会自己重试，相当于启动失败也能自愈。
    keeper = asyncio.create_task(template_runner.keeper())
    # M4b-C（D-34）：每日定点作业（09:30 逾期提醒 / 18:30 复盘提醒）——
    # 与模板 keeper 并列，不引 APScheduler；错过时点的当天作业在巡检中补跑。
    jobs_keeper = asyncio.create_task(jobs.keeper())
    try:
        yield
    finally:
        # 停掉兜底协程，否则关闭时会留下「Task was destroyed but it is pending」
        keeper.cancel()
        jobs_keeper.cancel()
        with suppress(asyncio.CancelledError):
            await keeper
        with suppress(asyncio.CancelledError):
            await jobs_keeper


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

install_error_handlers(app)

app.include_router(api_router, prefix="/api/v1")


@app.get("/api/v1/health", tags=["meta"])
def health() -> dict:
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": db_ready(),
    }


@app.get("/api/v1/health/ready", tags=["meta"])
def readiness() -> JSONResponse:
    """就绪探针：库不可用时 503，供 Docker healthcheck / nginx 使用。"""
    db = db_ready()
    return JSONResponse(
        status_code=200 if db["ok"] else 503,
        content={"status": "ready" if db["ok"] else "degraded", "database": db},
    )
