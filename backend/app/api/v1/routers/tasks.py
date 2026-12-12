"""任务接口（新规范样板：统一包裹 + 游标分页 + 幂等 + 冲突留存）。

M4a 第 3 步：读写一律先过权限点（require，权限矩阵 §四），列表/详情按
`scope_owner_ids()` 的数据范围过滤（§2.2）；范围外直访 → 403 ACL_DENIED + denied 审计。
说明：B7-α 起路由文件已整体迁入 api/v1/routers/（原「>8 个则迁移」的约定已兑现，ADR-018）。
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import get_uow
from app.core.policies import ensure_assign_capability, require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service
from app.modules.work.schemas import (
    SubtaskCreate,
    SubtaskPatch,
    TaskCreate,
    TaskListOut,
    TaskOut,
    TaskPatch,
    TimerMark,
)
from app.schemas.common import ApiResponse, decode_cursor, page_ok
from app.services import workflow as workflow_engine

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=TaskListOut)
def list_tasks(
    status: Optional[str] = Query(default=None, description="todo/doing/blocked/done/note/archived"),
    priority: Optional[str] = Query(default=None),
    project_id: Optional[int] = Query(default=None),
    work_date: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    work_date_from: Optional[date] = Query(default=None, description="起始日（含），YYYY-MM-DD"),
    work_date_to: Optional[date] = Query(default=None, description="截止日（含），YYYY-MM-DD"),
    open: bool = Query(default=False, description="仅未完结 todo/doing/blocked（含逾期）"),
    exclude_status: Optional[str] = Query(default=None, description="排除状态，逗号分隔，如 note,archived"),
    q: Optional[str] = Query(default=None, description="标题/描述关键字"),
    only_key: bool = Query(default=False, description="仅今日重点"),
    cursor: Optional[str] = Query(default=None),
    size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items, next_cursor, total = task_service.list_tasks(
        uow,
        scope_owner_ids(user),
        status=status,
        priority=priority,
        project_id=project_id,
        work_date=work_date,
        work_date_from=work_date_from,
        work_date_to=work_date_to,
        open=open,
        exclude_status=exclude_status,
        keyword=q,
        only_key=only_key,
        cursor=decode_cursor(cursor),
        size=size,
    )
    return page_ok(items, total, next_cursor, size)


@router.post("", response_model=ApiResponse[TaskOut], status_code=201)
def create_task(
    payload: TaskCreate,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = payload.model_dump(exclude_unset=True)
    # M-07：owner_id 只是「代建归属」，不是任务字段——不落库，先过 assign 能力判定。
    target_owner = data.pop("owner_id", None) or user.id
    ensure_assign_capability(user, target_owner)
    task = task_service.create_from_raw(
        uow,
        target_owner,
        data,
        actor_id=user.id,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    # TD-32：规则引擎挂载点（同一 UoW）——动作可能再改任务，返回前重读
    workflow_engine.evaluate(
        uow, "task_created", task, owner_id=target_owner, actor_id=user.id, device_id=device_id
    )
    refreshed = uow.tasks.get_any(task["id"])
    return {"data": task_service.serialize(refreshed) if refreshed else task, "meta": None}


@router.get("/{task_id}", response_model=ApiResponse[TaskOut])
def get_task(
    task_id: int,
    user: User = Depends(require("task:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    return {
        "data": task_service.get_task(uow, scope_owner_ids(user), task_id, actor=user),
        "meta": None,
    }


@router.patch("/{task_id}", response_model=ApiResponse[TaskOut])
def patch_task(
    task_id: int,
    payload: TaskPatch,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    patch = payload.model_dump(exclude_unset=True)  # 关键：保留显式 null
    before = uow.tasks.get_any(task_id)
    before_status = before.status if before is not None else None
    task = task_service.update_from_raw(
        uow, user.id, task_id, patch, client_op_id=client_op_id, device_id=device_id
    )
    # TD-32：更新事件先跑，状态确实变了再补 status_changed（与旧 logs 路由同序）
    workflow_engine.evaluate(
        uow, "task_updated", task, owner_id=user.id, actor_id=user.id, device_id=device_id
    )
    refreshed = uow.tasks.get_any(task_id)
    task = task_service.serialize(refreshed) if refreshed else task
    if before_status is not None and before_status != task["status"]:
        workflow_engine.evaluate(
            uow, "status_changed", task, owner_id=user.id, actor_id=user.id, device_id=device_id
        )
        refreshed = uow.tasks.get_any(task_id)
        task = task_service.serialize(refreshed) if refreshed else task
    return {"data": task, "meta": None}


@router.delete("/{task_id}", response_model=None)
def delete_task(
    task_id: int,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task_service.delete_task(uow, user.id, task_id, client_op_id=client_op_id, device_id=device_id)
    return {"data": None, "meta": None}


@router.post("/{task_id}/restore", response_model=ApiResponse[TaskOut])
def restore_task(
    task_id: int,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.restore_task(uow, user.id, task_id, client_op_id=client_op_id, device_id=device_id)
    return {"data": task, "meta": None}


@router.post("/{task_id}/focus", response_model=ApiResponse[TaskOut])
def add_focus(
    task_id: int,
    minutes: float = Query(ge=1, le=1440),
    kind: str = Query(default="focus"),
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.add_focus(
        uow,
        user.id,
        task_id,
        minutes,
        kind=kind,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    workflow_engine.evaluate(
        uow, "focus_added", task, owner_id=user.id, actor_id=user.id, device_id=device_id
    )
    refreshed = uow.tasks.get_any(task_id)
    return {"data": task_service.serialize(refreshed) if refreshed else task, "meta": None}


# ---------------- 计时 / 子任务（B5，工作中心 §四.11）----------------
# 不收 base_version：时间型/聚合内操作后写者胜，version bump 让并发 PATCH 后遇 409。
# M4a：与既有写路由同口径——先过 task:write，服务调用首参 user.id（owner 即本人）。


@router.post("/{task_id}/timer/start", response_model=ApiResponse[TaskOut])
def start_task_timer(
    task_id: int,
    payload: Optional[TimerMark] = None,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.start_timer(
        uow,
        user.id,
        task_id,
        at=payload.at if payload else None,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": task, "meta": None}


@router.post("/{task_id}/timer/stop", response_model=ApiResponse[TaskOut])
def stop_task_timer(
    task_id: int,
    payload: Optional[TimerMark] = None,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.stop_timer(
        uow,
        user.id,
        task_id,
        at=payload.at if payload else None,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    # TD-32：计时结束触发规则（与旧 logs 路由同名事件）
    workflow_engine.evaluate(
        uow, "timer_stopped", task, owner_id=user.id, actor_id=user.id, device_id=device_id
    )
    refreshed = uow.tasks.get_any(task_id)
    return {"data": task_service.serialize(refreshed) if refreshed else task, "meta": None}


@router.post("/{task_id}/subtasks", response_model=ApiResponse[TaskOut], status_code=201)
def create_subtask(
    task_id: int,
    payload: SubtaskCreate,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.add_subtask(
        uow,
        user.id,
        task_id,
        payload.title,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": task, "meta": None}


@router.patch("/{task_id}/subtasks/{subtask_id}", response_model=ApiResponse[TaskOut])
def patch_subtask(
    task_id: int,
    subtask_id: int,
    payload: SubtaskPatch,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.update_subtask(
        uow,
        user.id,
        task_id,
        subtask_id,
        title=payload.title,
        done=payload.done,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": task, "meta": None}


@router.delete("/{task_id}/subtasks/{subtask_id}", response_model=ApiResponse[TaskOut])
def delete_subtask(
    task_id: int,
    subtask_id: int,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    task = task_service.delete_subtask(
        uow,
        user.id,
        task_id,
        subtask_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )
    return {"data": task, "meta": None}
