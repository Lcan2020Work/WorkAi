"""统计接口。"""
from fastapi import APIRouter

from app.db import repository as repo
from app.schemas.log import TodayStats, WeekStats

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/today", response_model=TodayStats)
def today_stats() -> dict:
    repo.ensure_template_instances()
    return repo.get_today_stats()


@router.get("/week", response_model=WeekStats)
def week_stats() -> dict:
    return repo.get_week_stats()
