"""WorkAi 后端服务入口。"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.observability import install_observability, install_request_id_factory
from app.db import repository as repo
from app.db.engine import db_ready, init_models
from app.db.migration_status import (
    adopt_fresh_schema,
    is_fresh_db,
    log_startup_status,
    schema_status,
)
from app.services import jobs, template_runner

# M5-E：LogRecordFactory 必须先装再 basicConfig——格式里的 %(request_id)s 靠它注入，
# 未在请求上下文的日志（启动钩子/脚本）自动回落 "-"
install_request_id_factory()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s | %(message)s",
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
    # 全新空库探测必须在 init_db()（会建 legacy 表）之前：true 表示本次启动
    # 将用 create_all 建出全套结构 = 当前模型 = 迁移 head，建表后自动 stamp head
    # 纳管——否则 Docker 空卷首启会永远卡在「未纳管 503」。
    fresh_db = False
    try:
        fresh_db = settings.db_auto_create and is_fresh_db()
    except Exception:  # noqa: BLE001 —— 探测失败按非全新库处理，后续自检会报警
        logger.exception("全新库探测失败（跳过自动纳管）")
    # 顺序：旧表 DDL（只读历史快照）→ 新模型建表 → 模板物化 → 就绪
    repo.init_db()
    init_models()
    if fresh_db:
        try:
            adopt_fresh_schema()
            logger.info("全新空库已自动纳入迁移管理（stamp head）")
        except Exception:  # noqa: BLE001 —— 失败只告警：自检会报未纳管，可手工 upgrade
            logger.exception("全新空库自动纳管失败（可手工执行 alembic upgrade head）")
    # 迁移自检（2026-12 事故后置）：create_all 只建缺失表、不补旧表新列，
    # 库版本落后会让新列永远缺失、界面静默降级。只告警不挡启动；
    # `/health/ready` 会以 503 暴露同一状态，跑完 upgrade 即恢复。
    try:
        log_startup_status()
    except Exception:  # noqa: BLE001 —— 自检自身再坏也不能挡住启动
        logger.exception("迁移自检钩子异常")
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


def install_cors(target: FastAPI, cfg: Settings | None = None) -> None:
    """挂载 CORS（M5-B 抽成函数便于用例重建，不依赖模块级 app）。

    线上同源部署：`CORS_ORIGINS=[]` + `CORS_ORIGIN_REGEX=`（空串/空白归一为 None =
    正则放行关闭），跨源请求拿不到任何 `Access-Control-Allow-*`；开发默认仍放行
    localhost:5173 与 Capacitor 壳（配置里的非空正则）。
    """
    cfg = cfg or settings
    regex = cfg.cors_origin_regex.strip()
    target.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_origin_regex=regex or None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


install_cors(app)

# M5-E：观测中间件后挂 = 位于 CORS 外层，预检被拒/业务 500 也进访问日志（见 observability 模块注释）
install_observability(app)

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
    """就绪探针：库不可用或 schema 落后于迁移 head 时 503，供 Docker healthcheck / nginx 使用。

    迁移状态实时核对（非缓存启动结果）：运维跑完 `alembic upgrade head` 后
    无需重启服务即恢复就绪。未纳管库（无 alembic_version 表）同样视为未就绪——
    create_all 兜底建出的结构与 head 无法证明一致，2026-12 的卡片降级事故
    正是这种「看起来健康」的库。
    """
    db = db_ready()
    migrations = (
        schema_status()
        if db["ok"]
        else {"ok": False, "managed": None, "current": None, "head": None, "detail": "数据库不可用，跳过迁移自检"}
    )
    ready = db["ok"] and migrations["ok"]
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "degraded",
            "database": db,
            "migrations": migrations,
        },
    )
