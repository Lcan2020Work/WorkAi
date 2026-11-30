"""/api/v1 路由汇总。"""
from fastapi import APIRouter

from app.api.v1 import ai, logs, stats, templates, workflow

api_router = APIRouter()
api_router.include_router(logs.router)
api_router.include_router(stats.router)
api_router.include_router(ai.router)
api_router.include_router(templates.router)
api_router.include_router(workflow.router)
