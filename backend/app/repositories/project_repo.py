"""项目仓储。"""
from typing import List, Optional

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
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
        """兼容旧写法：log_entries.project 是字符串，迁移/新建时按名归类。

        为什么不用 `scalar_one_or_none()`：projects 只有 `UNIQUE(code)`，`(owner_id, name)`
        一直没有唯一约束，而这里偏偏按名取——一旦同名重复（并发 get-or-create 竞态、
        还原旧备份、绕过接口改库都能造成），`scalar_one_or_none()` 直接抛
        MultipleResultsFound → **该项目此后每次建单都 500**，不手工改库永远好不了
        （2026-12-01 生产库实测：projects id=7/8 同名「冒烟项目」）。
        `order_by(id).limit(1)` 不只是防爆：它保证多次调用永远落到同一行，
        而不是在重复行之间随机漂。
        并发插入的竞态由下面 `begin_nested()` 包住的 INSERT 托底。
        """
        name = (name or "").strip()[:120]
        if not name:
            return None
        found = self._find_by_name(name, owner_id)
        if found:
            return found
        project = Project(name=name, owner_id=owner_id)
        self._session.add(project)
        try:
            # 套 savepoint：冲突只回滚这一条 INSERT，不弄脏外层事务
            # （外层同事务里前面已做的改动不能跟着丢，否则一个竞态拆掉整单）。
            with self._session.begin_nested():
                self._session.flush()
        except IntegrityError:
            # 另一个请求刚好建了同名项目：重取即可，不该让用户看到 500。
            # 加了部分唯一索引后这条路才会命中（没索引时两行会静默共存）。
            self._session.expire_all()
            found = self._find_by_name(name, owner_id)
            if found is None:
                raise
            return found
        return project

    def _find_by_name(self, name: str, owner_id: Optional[int]) -> Optional[Project]:
        return self._session.execute(
            select(Project)
            .where(
                Project.name == name,
                Project.owner_id == owner_id,
                Project.deleted_at.is_(None),
            )
            .order_by(Project.id.asc())
            .limit(1)
        ).scalar_one_or_none()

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
