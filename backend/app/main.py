"""WorkAi 后端服务入口。"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.db import repository as repo
from app.db.engine import db_ready, init_models

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
)

settings = get_settings()
logger = logging.getLogger("workai.startup")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 顺序：旧表 DDL（过渡期）→ 新模型建表 → 双写桥自愈 → 就绪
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
    yield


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
