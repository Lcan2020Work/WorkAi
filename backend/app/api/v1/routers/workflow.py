"""工作流规则（自动化引擎）接口。"""

from fastapi import APIRouter, HTTPException, Query

from app.db import repository as repo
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
def dry_run(payload: DryRunRequest) -> dict:
    """用现有记录试运行规则（默认取最新一条），不落库。"""
    if payload.log_id is not None:
        sample = repo.get_log(payload.log_id)
        if sample is None:
            raise HTTPException(status_code=404, detail="样本记录不存在")
    else:
        recent = repo.list_logs(limit=1)
        sample = recent[0] if recent else None
    return engine.dry_run(payload.rule.model_dump(), sample)


@router.get("/events", response_model=list[WorkflowEventOut])
def list_events(limit: int = Query(default=50, ge=1, le=200)) -> list[dict]:
    return repo.list_workflow_events(limit)


@router.delete("/events", status_code=204)
def clear_events() -> None:
    repo.clear_workflow_events()
