"""工作记录 CRUD / 子任务 / 计时接口。"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.db import repository as repo
from app.schemas.log import (
    FocusAdd,
    LogCreate,
    LogOut,
    LogType,
    LogUpdate,
    SubtaskCreate,
    SubtaskOut,
    SubtaskUpdate,
)
from app.services import workflow as workflow_engine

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


@router.post("", response_model=LogOut, status_code=201)
def create_log(payload: LogCreate) -> dict:
    log_id = repo.add_log(
        payload.title,
        payload.type,
        payload.detail,
        payload.project,
        priority=payload.priority,
        due_date=payload.due_date,
        link=payload.link,
        tags=payload.tags,
    )
    workflow_engine.evaluate("log_created", repo.get_log(log_id))
    return repo.get_log(log_id)


@router.patch("/{log_id}", response_model=LogOut)
def update_log(log_id: int, payload: LogUpdate) -> dict:
    before = repo.get_log(log_id)
    if before is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    repo.update_log(log_id, **payload.model_dump(exclude_none=True))
    after = repo.get_log(log_id)
    workflow_engine.evaluate("log_updated", after)
    if before["type"] != after["type"]:
        workflow_engine.evaluate("type_changed", after)
    return repo.get_log(log_id)


@router.delete("/{log_id}", status_code=204)
def delete_log(log_id: int) -> None:
    if not repo.delete_log(log_id):
        raise HTTPException(status_code=404, detail="记录不存在")


# ---------- 计时 ----------
@router.post("/{log_id}/timer/start", response_model=LogOut)
def start_timer(log_id: int) -> dict:
    if not repo.start_timer(log_id):
        raise HTTPException(status_code=404, detail="记录不存在")
    return repo.get_log(log_id)


@router.post("/{log_id}/timer/stop", response_model=LogOut)
def stop_timer(log_id: int) -> dict:
    log = repo.stop_timer(log_id)
    if log is None:
        raise HTTPException(status_code=400, detail="没有进行中的计时")
    workflow_engine.evaluate("timer_stopped", log)
    return repo.get_log(log_id)


@router.post("/{log_id}/focus", response_model=LogOut)
def add_focus(log_id: int, payload: FocusAdd) -> dict:
    log = repo.add_focus(log_id, payload.minutes)
    if log is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    workflow_engine.evaluate("focus_added", log)
    return repo.get_log(log_id)


# ---------- 子任务 ----------
@router.post("/{log_id}/subtasks", response_model=SubtaskOut, status_code=201)
def create_subtask(log_id: int, payload: SubtaskCreate) -> dict:
    if repo.get_log(log_id) is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    subtask_id = repo.add_subtask(log_id, payload.title)
    conn_log = repo.get_log(log_id)
    return next(s for s in conn_log["subtasks"] if s["id"] == subtask_id)


@router.patch("/subtasks/{subtask_id}", response_model=SubtaskOut)
def update_subtask(subtask_id: int, payload: SubtaskUpdate) -> dict:
    if not repo.update_subtask(subtask_id, **payload.model_dump(exclude_none=True)):
        raise HTTPException(status_code=404, detail="子任务不存在")
    from app.db.session import get_connection

    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM subtasks WHERE id = ?", (subtask_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


@router.delete("/subtasks/{subtask_id}", status_code=204)
def delete_subtask(subtask_id: int) -> None:
    if not repo.delete_subtask(subtask_id):
        raise HTTPException(status_code=404, detail="子任务不存在")
