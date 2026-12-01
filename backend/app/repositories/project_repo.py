"""项目仓储。"""
from typing import List, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import Project, Task
from app.db.models.base import apply_patch, now_utc

PATCHABLE = {
    "name", "code", "description", "status", "color",
    "root_path", "open_command", "owner_name", "start_date", "target_date", "ext",
}


class ProjectRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list(self, owner_id: Optional[int], *, include_archived: bool = False) -> List[Project]:
        stmt = select(Project).where(
            Project.deleted_at.is_(None), Project.owner_id == owner_id
        )
        if not include_archived:
            stmt = stmt.where(Project.status != "archived")
        return list(self._session.execute(stmt.order_by(Project.id.asc())).scalars().all())

    def get(self, project_id: int, owner_id: Optional[int]) -> Optional[Project]:
        return self._session.execute(
            select(Project).where(
                Project.id == project_id,
                Project.owner_id == owner_id,
                Project.deleted_at.is_(None),
            )
        ).scalar_one_or_none()

    def get_or_create_by_name(self, name: str, owner_id: Optional[int]) -> Optional[Project]:
        """兼容旧写法：log_entries.project 是字符串，迁移/新建时按名归类。"""
        name = (name or "").strip()[:120]
        if not name:
            return None
        found = self._session.execute(
            select(Project).where(
                Project.name == name, Project.owner_id == owner_id, Project.deleted_at.is_(None)
            )
        ).scalar_one_or_none()
        if found:
            return found
        project = Project(name=name, owner_id=owner_id)
        self._session.add(project)
        self._session.flush()
        return project

    def create(self, owner_id: Optional[int], fields: dict) -> Project:
        payload = {k: v for k, v in fields.items() if k in PATCHABLE and v is not None}
        project = Project(**payload)
        project.owner_id = owner_id
        self._session.add(project)
        self._session.flush()
        return project

    def patch(self, project: Project, patch: dict) -> dict:
        changed = apply_patch(project, patch, PATCHABLE)
        project.version += 1
        self._session.flush()
        return changed

    def soft_delete(self, project: Project) -> None:
        project.deleted_at = now_utc()
        project.status = "archived"
        project.version += 1
        self._session.flush()

    def stats(self, project_id: int, owner_id: Optional[int] = None) -> dict:
        """case() 写法而非 sum(status='done')：后者在 PostgreSQL 下 sum(boolean) 会报错。"""
        stmt = (
            select(
                func.count().label("total"),
                func.sum(case((Task.status == "done", 1), else_=0)).label("done"),
                func.sum(case((Task.status == "doing", 1), else_=0)).label("doing"),
                func.sum(case((Task.status == "blocked", 1), else_=0)).label("blocked"),
                func.coalesce(func.sum(Task.spent_min), 0).label("spent_min"),
            )
            .where(Task.project_id == project_id, Task.deleted_at.is_(None))
        )
        if owner_id is not None:
            stmt = stmt.where(Task.owner_id == owner_id)
        row = self._session.execute(stmt).one()
        return {
            "total": row.total or 0,
            "done": int(row.done or 0),
            "doing": int(row.doing or 0),
            "blocked": int(row.blocked or 0),
            "spent_min": int(row.spent_min or 0),
        }
