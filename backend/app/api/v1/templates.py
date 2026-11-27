"""重复任务模板接口。"""
from fastapi import APIRouter, HTTPException

from app.db import repository as repo
from app.schemas.log import TemplateCreate, TemplateOut, TemplateUpdate

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("", response_model=list[TemplateOut])
def list_templates() -> list[dict]:
    return repo.list_templates()


@router.post("", response_model=TemplateOut, status_code=201)
def create_template(payload: TemplateCreate) -> dict:
    template_id = repo.add_template(
        payload.title,
        payload.recur,
        log_type=payload.type,
        project=payload.project,
        priority=payload.priority,
        weekday=payload.weekday,
    )
    return next(t for t in repo.list_templates() if t["id"] == template_id)


@router.patch("/{template_id}", response_model=TemplateOut)
def update_template(template_id: int, payload: TemplateUpdate) -> dict:
    fields = payload.model_dump(exclude_none=True)
    if "active" in fields:
        fields["active"] = 1 if fields["active"] else 0
    if not repo.update_template(template_id, **fields):
        raise HTTPException(status_code=404, detail="模板不存在")
    return next((t for t in repo.list_templates() if t["id"] == template_id), {})


@router.delete("/{template_id}", status_code=204)
def delete_template(template_id: int) -> None:
    if not repo.delete_template(template_id):
        raise HTTPException(status_code=404, detail="模板不存在")


@router.post("/run", response_model=dict)
def run_templates() -> dict:
    """立即按规则生成今日缺失的模板任务。"""
    return {"created": repo.ensure_template_instances()}
