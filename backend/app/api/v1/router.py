"""/api/v1 路由汇总。"""
from fastapi import APIRouter

from app.api.v1 import (
    ai,
    logs,
    overview,
    projects,
    stats,
    sync,
    tasks,
    templates,
    workflow,
)

api_router = APIRouter()
api_router.include_router(logs.router)
api_router.include_router(tasks.router)  # 新规范样板：M1 起 tasks 逐步取代 logs
api_router.include_router(projects.router)  # M1 只读（写接口推迟，见 projects.py 模块注释）
api_router.include_router(overview.router)  # M1 首屏唯一数据源
api_router.include_router(stats.router)
api_router.include_router(ai.router)
api_router.include_router(templates.router)
api_router.include_router(workflow.router)
api_router.include_router(sync.router)
