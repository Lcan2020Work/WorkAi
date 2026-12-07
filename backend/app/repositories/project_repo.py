"""项目仓储。"""

from typing import Any, List, Optional

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import OPEN_STATUSES, PROGRESS_EXCLUDED_STATUSES, Project, Task
from app.db.models.base import apply_patch, now_utc
from app.modules.work.task_repo import _as_date

PATCHABLE = {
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


class ProjectRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list(
        self,
        owner_id: Optional[int],
        *,
        include_archived: bool = False,
        status: Optional[str] = None,
        recent_first: bool = False,
    ) -> List[Project]:
        """项目列表。

        两个参数为 `/overview` 与「卡片数 == 明细接口条数」一致性锚点（§四.4）而加：
        - `status`：给定即**精确等于**该状态，优先级高于 `include_archived`——
          后者是「排除」语义（`!= archived`），而卡片要的是「只要 active」（`=`），
          将来多了 paused 等状态时两者给出的集合不同，不能混用。
        - `recent_first`：卡片按「最近动过」排。必带 `id DESC` 做同值兜底：
          `updated_at` 在大面积回填/迁移后极可能并列，没有次级键则排序不确定，
          同一次首屏刷两次项目会自己换位。
        """
        stmt = select(Project).where(Project.deleted_at.is_(None), Project.owner_id == owner_id)
        if status is not None:
            stmt = stmt.where(Project.status == status)
        elif not include_archived:
            stmt = stmt.where(Project.status != "archived")
        if recent_first:
            stmt = stmt.order_by(Project.updated_at.desc(), Project.id.desc())
        else:
            stmt = stmt.order_by(Project.id.asc())
        return list(self._session.execute(stmt).scalars().all())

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

    def get_by_name(self, name: str, owner_id: Optional[int]) -> Optional[Project]:
        """按名取（M2-A 写接口的重名校验）；与 get_or_create_by_name 同一套谓词。"""
        return self._find_by_name((name or "").strip()[:120], owner_id)

    def get_by_client_uuid(self, client_uuid: str, owner_id: Optional[int]) -> Optional[Project]:
        """离线新建的回映射键（与 Task.client_uuid 同口径，M2-A）。"""
        if not client_uuid:
            return None
        return self._session.execute(
            select(Project)
            .where(
                Project.client_uuid == client_uuid,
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
        # client_uuid 不在 PATCHABLE（不可改），但创建时必须带上：离线新建的回映射键
        client_uuid = fields.get("client_uuid")
        if client_uuid:
            project.client_uuid = client_uuid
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

    def stats(self, project_id: int, owner_id: Optional[int] = None, *, today: Any = None) -> dict:
        """项目进度聚合，口径见 [工作中心.md §四.4](../../../docs/30-PRODUCT/工作中心.md)。

        两个跨方言的写法约束（都不能改成更短的写法）：
        - 用 `case()` 而不是 `sum(status='done')`：后者在 PostgreSQL 下 `sum(boolean)` 直接报错。
        - `today` 由调用方注入，仓储不自己取当前日（见下面逾期段的注释）。
        """
        visible: List[Any] = [Task.project_id == project_id, Task.deleted_at.is_(None)]
        if owner_id is not None:
            visible.append(Task.owner_id == owner_id)

        # TD-27：分母排除 note/archived。写成条件求和而不是给整条语句加 where，是因为
        # spent_min 必须继续统计全部可见行——随笔上记的工时是真花掉的时间，把它从
        # 投入里剔掉会让「这个项目花了多久」跟着虚低（那是另一个错数，不是修正）。
        stmt = select(
            func.sum(case((Task.status.notin_(PROGRESS_EXCLUDED_STATUSES), 1), else_=0)).label("total"),
            func.sum(case((Task.status == "done", 1), else_=0)).label("done"),
            func.sum(case((Task.status == "doing", 1), else_=0)).label("doing"),
            func.sum(case((Task.status == "blocked", 1), else_=0)).label("blocked"),
            func.coalesce(func.sum(Task.spent_min), 0).label("spent_min"),
        ).where(*visible)
        row = self._session.execute(stmt).one()
        total = int(row.total or 0)
        done = int(row.done or 0)

        # 逾期数：`status IN OPEN AND COALESCE(due_date, work_date) < today`（§四.4）。
        # today 不自己算：SQLite 的 CURRENT_DATE 是 UTC、PG 是服务器本地
        # （base.py L27-L28 已记录该差异），在 SQL 里取当天会让同一个项目在两台机器上
        # 给出不同的逾期数，也没法用注入时钟写单测。调用方按 Settings.local_timezone
        # 换算后传进来（§五.4 / TD-26）。
        overdue_count: Optional[int] = None
        day = _as_date(today)
        if day is not None:
            overdue_count = int(
                self._session.execute(
                    select(func.count())
                    .select_from(Task)
                    .where(
                        *visible,
                        Task.status.in_(OPEN_STATUSES),
                        func.coalesce(Task.due_date, Task.work_date) < day,
                    )
                ).scalar_one()
                or 0
            )

        return {
            "total": total,
            "done": done,
            "doing": int(row.doing or 0),
            "blocked": int(row.blocked or 0),
            "spent_min": int(row.spent_min or 0),
            # 无分母 → None（前端显示「—」）而不是 0.0：把「一条还没做」显示成
            # 「进度 0%」等于伪造了一个结论（§三 通用规则 3）
            "progress": (done / total) if total else None,
            "overdue_count": overdue_count,
        }
