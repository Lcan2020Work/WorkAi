"""项目用例服务（M2-A：写接口 + sync `entity:'project'`）。

M1 只读的原因写死在 `api/v1/routers/projects.py` 模块注释里：同步协议只认 task，
项目可写会往 change_log 里塞没人能应用的记录。本批（M2-A）把协议扩到 project 后，
这条前置解除——写入口与 change_log 同事务落地，离线新建按 `client_uuid` 回映射。

重名策略：**显式拒绝**（`PROJECT_NAME_DUPLICATED`）而不是静默复用。
「新建」变成「改旧」是静默丢操作；任务挂靠的隐式建仍走 `get_or_create_by_name()`。
"""

import logging
from typing import Any, Dict, Optional

from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models import Project
from app.db.uow import UnitOfWork

logger = logging.getLogger("workai.project")

ENTITY = "project"

# 可创建/可改字段（与 ProjectRepository.PATCHABLE 对齐；client_uuid 单独处理）
_FIELDS = {
    "name",
    "code",
    "description",
    "status",
    "color",
    "root_path",
    "open_command",
    "owner_name",
    "start_date",
    "target_date",
    "ext",
}


def serialize(project: Project) -> dict:
    return {
        "id": project.id,
        "owner_id": project.owner_id,
        "name": project.name,
        "code": project.code,
        "description": project.description,
        "status": project.status,
        "color": project.color,
        "root_path": project.root_path,
        "open_command": project.open_command,
        "owner_name": project.owner_name,
        "start_date": project.start_date.isoformat() if project.start_date else None,
        "target_date": project.target_date.isoformat() if project.target_date else None,
        "version": project.version,
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
    }


def _require(uow: UnitOfWork, owner_id: Optional[int], project_id: int) -> Project:
    project = uow.projects.get(project_id, owner_id)
    if project is None:
        raise NotFoundError("项目不存在", code="PROJECT_NOT_FOUND")
    return project


def _record_conflict(
    uow: UnitOfWork,
    project: Project,
    patch: dict,
    base_version: Optional[int],
    client_op_id: Optional[str],
    device_id: Optional[str],
) -> None:
    uow.conflicts.record_durable(
        entity_type=ENTITY,
        entity_id=str(project.id),
        owner_id=project.owner_id,
        device_id=device_id,
        client_op_id=client_op_id,
        reason="version_mismatch",
        base_version=base_version,
        local_patch=patch,
        server_snapshot=serialize(project),
    )


def create_project(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    client_uuid = data.pop("client_uuid", None)
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        raise ValidationError("项目名称不能为空", code="PROJECT_NAME_REQUIRED")
    if client_op_id and uow.changes.exists_op(client_op_id):
        existing = uow.projects.get_by_client_uuid(client_uuid or "", owner_id)
        if existing is not None:
            logger.info("幂等命中，跳过重复创建 client_op_id=%s", client_op_id)
            return serialize(existing)
    if uow.projects.get_by_name(name, owner_id) is not None:
        raise ConflictError(f"项目「{name}」已存在", code="PROJECT_NAME_DUPLICATED")
    data["name"] = name
    try:
        project = uow.projects.create(owner_id, {**data, "client_uuid": client_uuid})
    except IntegrityError as exc:  # 并发同名：唯一索引兜底
        raise ConflictError(f"项目「{name}」已存在", code="PROJECT_NAME_DUPLICATED") from exc
    uow.changes.record(
        ENTITY,
        project.id,
        "create",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=serialize(project),
        version_after=project.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    return serialize(project)


def update_project(
    uow: UnitOfWork,
    owner_id: Optional[int],
    project_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    project = _require(uow, owner_id, project_id)
    data = {k: v for k, v in patch.items() if k in _FIELDS or k == "client_uuid"}
    base_version = patch.get("base_version")
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(project)
    if base_version is not None and base_version != project.version:
        _record_conflict(uow, project, data, base_version, client_op_id, device_id)
        raise ConflictError(
            "项目已被其它端修改，请刷新后重试",
            code="PROJECT_VERSION_CONFLICT",
            details={
                "project_id": project_id,
                "server_version": project.version,
                "base_version": base_version,
                "server": serialize(project),
            },
        )
    if "name" in data:
        name = str(data.get("name") or "").strip()[:120]
        if not name:
            raise ValidationError("项目名称不能为空", code="PROJECT_NAME_REQUIRED")
        other = uow.projects.get_by_name(name, owner_id)
        if other is not None and other.id != project.id:
            raise ConflictError(f"项目「{name}」已存在", code="PROJECT_NAME_DUPLICATED")
        data["name"] = name
    try:
        changed = uow.projects.patch(project, data)
    except IntegrityError as exc:
        raise ConflictError("项目名称已被占用", code="PROJECT_NAME_DUPLICATED") from exc
    if changed:
        uow.changes.record(
            ENTITY,
            project.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch=changed,
            version_after=project.version,
            device_id=device_id,
            client_op_id=client_op_id,
        )
    return serialize(project)


def delete_project(
    uow: UnitOfWork,
    owner_id: Optional[int],
    project_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    project = _require(uow, owner_id, project_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return
    uow.projects.soft_delete(project)
    uow.changes.record(
        ENTITY,
        project.id,
        "delete",
        owner_id=owner_id,
        actor_id=owner_id,
        patch={"name": project.name, "summary_only": True},
        version_after=project.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )