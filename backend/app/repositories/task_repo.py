"""任务仓储。

可见范围当前 = 未软删除 + owner 匹配；M4 换成 scope（self/group/all）注入，
调用方签名不变，避免二次改造。
"""
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import Tag, Task, TaskTag
from app.db.models.base import apply_patch, now_utc

# 可创建字段
CREATABLE = {
    "title", "detail", "status", "priority", "work_date", "due_date", "project_id",
    "link", "external_ref", "plan_min", "spent_min", "is_key", "sort_order",
    "outcome_flags", "source", "source_ref", "ext", "client_uuid",
}
# 可 patch 字段（不含 client_uuid 等只写字段）
PATCHABLE = CREATABLE - {"client_uuid"}


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ---------------- 读 ----------------
    def _base(self, owner_id: Optional[int]):
        return (
            select(Task)
            .options(
                joinedload(Task.project),
                joinedload(Task.subtasks),
                joinedload(Task.task_tags).joinedload(TaskTag.tag),
            )
            .where(Task.deleted_at.is_(None))
            .where(Task.owner_id == owner_id)
        )

    def get(self, task_id: int, owner_id: Optional[int]) -> Optional[Task]:
        stmt = self._base(owner_id).where(Task.id == task_id)
        return self._session.execute(stmt).unique().scalar_one_or_none()

    def get_by_client_uuid(self, client_uuid: str, owner_id: Optional[int]) -> Optional[Task]:
        if not client_uuid:
            return None
        stmt = (
            select(Task)
            .where(Task.client_uuid == client_uuid, Task.owner_id == owner_id)
            .order_by(Task.id.asc())
        )
        return self._session.execute(stmt).unique().scalars().first()

    def list_page(
        self,
        owner_id: Optional[int],
        *,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        project_id: Optional[int] = None,
        work_date: Optional[str] = None,
        keyword: Optional[str] = None,
        only_key: bool = False,
        include_note: bool = True,
        cursor: Optional[int] = None,
        size: int = 50,
    ) -> Tuple[List[Task], Optional[int], int]:
        stmt = self._base(owner_id)
        if status:
            stmt = stmt.where(Task.status == status)
        elif not include_note:
            stmt = stmt.where(Task.status != "note")
        if priority:
            stmt = stmt.where(Task.priority == priority)
        if project_id:
            stmt = stmt.where(Task.project_id == project_id)
        if work_date:
            stmt = stmt.where(func.date(Task.work_date) == work_date)
        if only_key:
            stmt = stmt.where(Task.is_key.is_(True))
        if keyword:
            like = f"%{keyword}%"
            stmt = stmt.where(or_(Task.title.like(like), Task.detail.like(like)))
        if cursor:
            stmt = stmt.where(Task.id < cursor)  # 倒序游标：更小的 id 即下一页
        stmt = stmt.order_by(Task.id.desc()).limit(size + 1)

        # unique() 是 Result 的方法，不是 Select 的——joinedload 一对多会重复父行，必须去重
        rows = list(self._session.execute(stmt).unique().scalars().all())
        has_more = len(rows) > size
        items = rows[:size]

        total_stmt = (
            select(func.count())
            .select_from(Task)
            .where(Task.deleted_at.is_(None), Task.owner_id == owner_id)
        )
        total = int(self._session.execute(total_stmt).scalar_one())
        return items, (items[-1].id if has_more and items else None), total

    # ---------------- 写 ----------------
    def create(self, owner_id: Optional[int], fields: Dict[str, Any]) -> Task:
        payload = {k: v for k, v in fields.items() if k in CREATABLE and v is not None}
        task = Task(**payload)
        task.owner_id = owner_id
        if task.status == "done" and task.completed_at is None:
            task.completed_at = now_utc()
        self._session.add(task)
        self._session.flush()
        return task

    def patch(self, task: Task, patch: Dict[str, Any]) -> Dict[str, Any]:
        """显式 null = 清空（修复 D8）；status 进出 done 时自动维护 completed_at。"""
        changed = apply_patch(task, patch, PATCHABLE)
        if "status" in changed:
            if changed["status"] == "done":
                task.completed_at = task.completed_at or now_utc()
            else:
                task.completed_at = None
        task.version += 1
        self._session.flush()
        return changed

    def soft_delete(self, task: Task) -> None:
        task.deleted_at = now_utc()
        task.version += 1
        self._session.flush()

    def restore(self, task: Task) -> None:
        task.deleted_at = None
        task.version += 1
        self._session.flush()

    def add_focus(self, task: Task, minutes: float) -> None:
        task.spent_min = int((task.spent_min or 0) + minutes)
        task.version += 1
        self._session.flush()

    # ---------------- 标签 ----------------
    def sync_tags(self, task: Task, names: List[str]) -> List[str]:
        """全量覆盖式同步标签：脏名清洗 + 去重 + 上限 12。"""
        cleaned: List[str] = []
        for raw in names or []:
            name = str(raw).strip()[:40]
            if name and name not in cleaned:
                cleaned.append(name)
        cleaned = cleaned[:12]

        current = {tt.tag.name for tt in task.task_tags if tt.tag is not None}
        if current == set(cleaned):
            return cleaned

        for tt in list(task.task_tags):
            task.task_tags.remove(tt)
        self._session.flush()

        for name in cleaned:
            tag = self._session.execute(
                select(Tag).where(Tag.name == name, Tag.owner_id == task.owner_id)
            ).scalar_one_or_none()
            if tag is None:
                tag = Tag(name=name, owner_id=task.owner_id)
                self._session.add(tag)
                self._session.flush()
            task.task_tags.append(TaskTag(tag_id=tag.id))
        self._session.flush()
        return cleaned
