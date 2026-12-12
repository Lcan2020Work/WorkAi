"""工作流规则（自动化引擎）接口。"""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.deps import get_uow
from app.db import repository as repo
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service
from app.schemas.workflow import (
    DryRunRequest,
    DryRunResponse,
    RuleCreate,
    RuleOut,
    RuleUpdate,
    WorkflowEventOut,
)
from app.services import workflow as engine

router = APIRouter(prefix="/workflow", tags=["workflow"])


@router.get("/rules", response_model=list[RuleOut])
def list_rules() -> list[dict]:
    return repo.list_rules()


@router.post("/rules", response_model=RuleOut, status_code=201)
def create_rule(payload: RuleCreate) -> dict:
    rule_id = repo.add_rule(
        payload.name,
        payload.trigger,
        payload.conditions.model_dump(exclude_none=True),
        [a.model_dump(exclude_none=True) for a in payload.actions],
    )
    return repo.get_rule(rule_id)


@router.patch("/rules/{rule_id}", response_model=RuleOut)
def update_rule(rule_id: int, payload: RuleUpdate) -> dict:
    fields = payload.model_dump(exclude_none=True)
    if "conditions" in fields:
        fields["conditions"] = payload.conditions.model_dump(exclude_none=True)
    if "actions" in fields:
        fields["actions"] = [a.model_dump(exclude_none=True) for a in payload.actions]
    if not repo.update_rule(rule_id, **fields):
        raise HTTPException(status_code=404, detail="规则不存在")
    return repo.get_rule(rule_id)


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int) -> None:
    if not repo.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="规则不存在")


@router.post("/dry-run", response_model=DryRunResponse)
def dry_run(payload: DryRunRequest, uow: UnitOfWork = Depends(get_uow)) -> dict:
    """用现有任务试运行规则（默认取最新一条），不落库。"""
    if payload.task_id is not None:
        task = uow.tasks.get_any(payload.task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="样本任务不存在")
    else:
        items, _, _ = uow.tasks.list_page_scoped(None, size=1)
        task = items[0] if items else None
    sample = task_service.serialize(task) if task is not None else None
    return engine.dry_run(payload.rule.model_dump(), sample)


@router.get("/events", response_model=list[WorkflowEventOut])
def list_events(limit: int = Query(default=50, ge=1, le=200)) -> list[dict]:
    return repo.list_workflow_events(limit)


@router.delete("/events", status_code=204)
def clear_events() -> None:
    repo.clear_workflow_events()
