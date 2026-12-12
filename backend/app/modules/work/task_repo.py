"""任务仓储。

可见范围当前 = 未软删除 + owner 匹配；M4 换成 scope（self/group/all）注入，
调用方签名不变，避免二次改造。
"""

from datetime import date as date_type
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import case, false, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    OPEN_STATUSES,
    PROGRESS_EXCLUDED_STATUSES,
    WORK_STATUSES,
    Tag,
    Task,
    TaskTag,
)
from app.db.models.base import apply_patch, now_utc

# 可创建字段
CREATABLE = {
    "title",
    "detail",
    "status",
    "priority",
    "work_date",
    "due_date",
    "project_id",
    "link",
    "external_ref",
    "plan_min",
    "spent_min",
    "is_key",
    "sort_order",
    "outcome_flags",
    "source",
    "source_ref",
    "ext",
    "client_uuid",
    # TD-29：桥接的计时字段原来不在白名单里被静默丢弃，tasks 永远拿不到
    # started/ended，且 _diff 每次计时写入都判「幻影漂移」白跑一次 update。
    "started_at",
    "ended_at",
}
# 可 patch 字段（不含 client_uuid 等只写字段）
PATCHABLE = CREATABLE - {"client_uuid"}

# 查询范围哨兵（M4a 第 3 步）：区分「没传该参数」与「明确传 None=不过滤」。
_UNSET: Any = object()


def _as_date(value: Any) -> Optional[date_type]:
    """把日期范围入参归一成 `date`；None / 空串 = 不限制。

    为什么不在 SQL 里直接拿字符串比：`work_date` 是 **Date 列**，用 'YYYY-MM-DD' 串
    在 SQLite 上靠字典序侥幸成立，换到 PG 就是类型错误（库里实测 work_date 全是
    10 位纯日期，0002 迁移也只写 `str(...)[:10]`，所以类型化比较既能走索引又安全）。
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_type):
        return value
    try:
        return date_type.fromisoformat(str(value).strip()[:10])
    except ValueError as exc:
        raise ValueError(f"日期参数不合法（期望 YYYY-MM-DD）：{value!r}") from exc


def _as_status_list(value: Any) -> List[str]:
    """`exclude_status` 允许 'note,archived' 或序列，统一成列表。"""
    if not value:
        return []
    raw: Sequence[Any] = value.split(",") if isinstance(value, str) else list(value)
    return [str(item).strip() for item in raw if str(item).strip()]


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ---------------- 读 ----------------
    def _owner_predicates(self, *, owner_id: Any = _UNSET, owner_ids: Any = _UNSET) -> List[Any]:
        """归属谓词（M4a 第 3 步）：owner_id=精确匹配；owner_ids=None 不过滤（all），
        空列表给恒假谓词（不返回任何行，绝不退化成不过滤）。"""
        preds: List[Any] = []
        if owner_id is not _UNSET:
            preds.append(Task.owner_id == owner_id)
        if owner_ids is not _UNSET:
            if owner_ids is not None:
                ids = [int(i) for i in owner_ids]
                preds.append(Task.owner_id.in_(ids) if ids else false())
        return preds

    def _base_scoped(self, *, owner_id: Any = _UNSET, owner_ids: Any = _UNSET):
        stmt = (
            select(Task)
            .options(
                joinedload(Task.project),
                joinedload(Task.subtasks),
                joinedload(Task.task_tags).joinedload(TaskTag.tag),
            )
            .where(Task.deleted_at.is_(None))
        )
        for pred in self._owner_predicates(owner_id=owner_id, owner_ids=owner_ids):
            stmt = stmt.where(pred)
        return stmt

    def _base(self, owner_id: Optional[int]):
        """M0–M3 单归属基座（get / get_by_client_uuid 沿用）；新查询走 _base_scoped。"""
        return self._base_scoped(owner_id=owner_id)

    def get(self, task_id: int, owner_id: Optional[int]) -> Optional[Task]:
        stmt = self._base(owner_id).where(Task.id == task_id)
        return self._session.execute(stmt).unique().scalar_one_or_none()

    def get_any(self, task_id: int) -> Optional[Task]:
        """不按归属人过滤的单条读取（M4a 第 3 步）：调用方必须先算好 scope 再自行
        比对——「不存在(404) / 越权(403)」的区分发生在服务层，而不是靠 WHERE 掩盖。"""
        stmt = self._base_scoped().where(Task.id == task_id)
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

    def exists_source_instance(
        self, owner_id: Optional[int], source: str, source_ref: str, work_date: date_type
    ) -> bool:
        """模板物化的幂等判据（TD-32）：同一来源同一天最多一条。

        `source/source_ref` 取代旧 `log_entries.source_template_id`；**软删行也算已建**——
        用户主动删掉今日实例后，跨日兜底/强制重跑不得把它复活。
        """
        stmt = (
            select(Task.id)
            .where(
                Task.owner_id == owner_id,
                Task.source == source,
                Task.source_ref == source_ref,
                Task.work_date == work_date,
            )
            .limit(1)
        )
        return self._session.execute(stmt).first() is not None

    def list_page(
        self,
        owner_id: Optional[int],
        **filters: Any,
    ) -> Tuple[List[Task], Optional[int], int]:
        """单归属分页（M0–M3 调用口径不变）。"""
        return self._list_page(owner_id=owner_id, **filters)

    def list_page_scoped(
        self,
        owner_ids: Optional[Sequence[int]],
        **filters: Any,
    ) -> Tuple[List[Task], Optional[int], int]:
        """按数据范围分页（M4a 第 3 步）：owner_ids=None 不过滤（all 范围），
        列表=限定集合；空集合给恒假谓词（**绝不**退化成不过滤）。"""
        return self._list_page(owner_ids=owner_ids, **filters)

    def _list_page(
        self,
        *,
        owner_id: Any = _UNSET,
        owner_ids: Any = _UNSET,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        project_id: Optional[int] = None,
        work_date: Optional[str] = None,
        work_date_from: Any = None,
        work_date_to: Any = None,
        open: bool = False,
        exclude_status: Any = None,
        keyword: Optional[str] = None,
        only_key: bool = False,
        include_note: bool = True,
        cursor: Optional[int] = None,
        size: int = 50,
    ) -> Tuple[List[Task], Optional[int], int]:
        # 谓词只拼一次，列表与 total 共用（TD-25）：两处各写一套迟早会长歪，
        # 而明细页「共 N 条」一旦与首屏卡片不一致，用户第一反应是数据错了。
        where: List[Any] = [
            Task.deleted_at.is_(None),
            *self._owner_predicates(owner_id=owner_id, owner_ids=owner_ids),
        ]
        if status:
            where.append(Task.status == status)
        elif not include_note:
            where.append(Task.status != "note")
        if open:
            # 与 status 同时传时是 AND 关系（交集）；接口层不会两个一起发
            where.append(Task.status.in_(OPEN_STATUSES))
        excluded = _as_status_list(exclude_status)
        if excluded:
            where.append(Task.status.notin_(excluded))
        if priority:
            where.append(Task.priority == priority)
        if project_id:
            where.append(Task.project_id == project_id)
        if work_date:
            where.append(func.date(Task.work_date) == work_date)
        date_from = _as_date(work_date_from)
        if date_from is not None:
            where.append(Task.work_date >= date_from)  # 含边界
        date_to = _as_date(work_date_to)
        if date_to is not None:
            where.append(Task.work_date <= date_to)  # 含边界
        if only_key:
            where.append(Task.is_key.is_(True))
        if keyword:
            like = f"%{keyword}%"
            where.append(or_(Task.title.like(like), Task.detail.like(like)))

        stmt = self._base_scoped().where(*where)
        if cursor:
            # 游标只负责翻页，**不进 total**：否则翻到第二页「共 N 条」会缩水
            stmt = stmt.where(Task.id < cursor)  # 倒序游标：更小的 id 即下一页
        stmt = stmt.order_by(Task.id.desc()).limit(size + 1)

        # unique() 是 Result 的方法，不是 Select 的——joinedload 一对多会重复父行，必须去重
        rows = list(self._session.execute(stmt).unique().scalars().all())
        has_more = len(rows) > size
        items = rows[:size]

        # 过滤条件只落在 Task 列上，所以 count 不需要跟着 joinedload（带上会重复计数）
        total_stmt = select(func.count()).select_from(Task).where(*where)
        total = int(self._session.execute(total_stmt).scalar_one())
        return items, (items[-1].id if has_more and items else None), total

    # ---------------- 首屏聚合（工作中心.md §四）----------------
    # 下面的查询一律只打 tasks 表（§八.1：/overview 的任何数字只能来自 tasks/projects）。
    # 刻意不复用 list_page 的排序：卡片要「逾期置顶」，明细页要 id 倒序游标；但 count
    # 谓词必须与 list_page(open=True, work_date_to=today) 等价——这条等价关系由
    # tests/test_overview.py 的跨接口一致性断言锁住，不靠人记。

    def open_until(
        self, owner_id: Optional[int], today: date_type, *, limit: int = 10
    ) -> Tuple[int, int, List[Task]]:
        """今日待办（含逾期欠账）→ `(count, overdue_count, items)`（§四.2）。

        为什么谓词是 `work_date <= today` 而不是 `= today`：只查当天时，昨天没做完的
        事在新的一天**从世界上消失**，这是需求 13 之外的另一种丢数据。生产库实测过：
        今日新增 0 条而逾期欠账 4 条（含 2 条 urgent），旧写法下首屏就是一张空卡。

        `count` 是去掉 LIMIT 的总数：用户必须看到「其实还欠 7 条」而不是「只 10 条」。
        """
        where = [
            Task.deleted_at.is_(None),
            Task.owner_id == owner_id,
            Task.status.in_(OPEN_STATUSES),
            Task.work_date <= today,
        ]
        overdue_where = where + [Task.work_date < today]
        count = int(
            self._session.execute(select(func.count()).select_from(Task).where(*where)).scalar_one() or 0
        )
        overdue_count = int(
            self._session.execute(select(func.count()).select_from(Task).where(*overdue_where)).scalar_one()
            or 0
        )
        # 逾期置顶在 SQLite 下写 `(work_date < today) DESC` 也能跑，但换 PG 就撞
        # boolean 排序的类型坑，统一用 case()（与 project_repo.stats 同一理由）。
        priority_rank = case(
            (Task.priority == "urgent", 0),
            (Task.priority == "important", 1),
            (Task.priority == "normal", 2),
            else_=3,
        )
        stmt = (
            select(Task)
            .options(joinedload(Task.project))
            .where(*where)
            .order_by(
                case((Task.work_date < today, 1), else_=0).desc(),
                priority_rank.asc(),
                func.coalesce(Task.due_date, Task.work_date).asc(),
                Task.id.desc(),
            )
            .limit(limit)
        )
        items = list(self._session.execute(stmt).unique().scalars().all())
        return count, overdue_count, items

    def done_between(
        self,
        owner_id: Optional[int],
        start_utc: datetime,
        end_utc: datetime,
        *,
        limit: int = 10,
    ) -> Tuple[int, List[Task]]:
        """今日完成（§四.3）→ `(count, items)`。

        日界区间由调用方用 `clock.day_bounds_utc()` 算好后传进来，**不在 SQL 里换算
        时区**：一来 SQLite 没有 `AT TIME ZONE`、PG 的又依赖 session TimeZone，同一段
        SQL 在两个后端会给出不同的「今天」；二来 `date(<tz>(col))` 用不上
        `ix_tasks_owner_completed`，首屏会退化成全表扫。

        `COALESCE(completed_at, updated_at)` 不能省：0002 桥接出的行有
        `status='done'` 但 `completed_at IS NULL`（实测 tasks.id=2），只按
        completed_at 过滤会让「已完成」少于明细页（D-2）。
        区间是半开的 `[start, end)`，end 是**次日本地零点**而不是「起点 + 24h」。
        """
        stamp = func.coalesce(Task.completed_at, Task.updated_at)
        where = [
            Task.deleted_at.is_(None),
            Task.owner_id == owner_id,
            Task.status == "done",
            stamp >= start_utc,
            stamp < end_utc,
        ]
        count = int(
            self._session.execute(select(func.count()).select_from(Task).where(*where)).scalar_one() or 0
        )
        stmt = (
            select(Task)
            .options(joinedload(Task.project))
            .where(*where)
            .order_by(stamp.desc(), Task.id.desc())
            .limit(limit)
        )
        return count, list(self._session.execute(stmt).unique().scalars().all())

    def focus_on(self, owner_id: Optional[int], work_date: date_type) -> int:
        """今日投入分钟（§四.3）——委托 `focus_between(当日, 当日)`，只有一份 SQL。

        两个刻意保留的不对称：
        1. **继续含 note**（随笔）：随笔上花掉的时间是真发生过的，剔掉会让
           「今天花了多久」跟着虚低——与 progress 分母排除 note 并存，
           跟 project_repo.stats() 的 spent_min 同一个取舍。
        2. 取 `SUM(tasks.spent_min)` 而不是 `SUM(time_entries.minutes)`：桥接只在新建时
           补一条 manual 明细，后续增长只动 spent_min（DOMAIN-MODEL §4.2）。
           因此**禁止**在单测里断言「spent_min == SUM(time_entries.minutes)」。
        """
        return self.focus_between(owner_id, work_date, work_date)

    def focus_between(self, owner_id: Optional[int], date_from: date_type, date_to: date_type) -> int:
        """区间内投入分钟（含边界），**不带状态过滤**（含 note/archived）。

        §四.8 的 `status_counts.*.focus_min` 与 §四.3 的 `done_today.focus_min`
        共用这一份谓词：同屏两个「今日专注」必须相等，不允许各写一套 SQL。
        """
        return int(
            self._session.execute(
                select(func.coalesce(func.sum(Task.spent_min), 0)).where(
                    Task.deleted_at.is_(None),
                    Task.owner_id == owner_id,
                    Task.work_date >= date_from,
                    Task.work_date <= date_to,
                )
            ).scalar_one()
            or 0
        )

    def last_activity_at(self, owner_id: Optional[int]) -> Optional[datetime]:
        """成员最后活动时刻（M4b-C 看板 §5.1）：本人未软删任务的 MAX(updated_at)。

        只打 tasks 表（§八.1 同数据源纪律）；没有任何任务时返回 None，前端显示「—」。
        作业侧「连续 2 个工作日无更新」也消费本方法——口径只有这一份。
        """
        stmt = select(func.max(Task.updated_at)).where(
            Task.deleted_at.is_(None), Task.owner_id == owner_id
        )
        return self._session.execute(stmt).scalar_one()

    def status_distribution(
        self, owner_id: Optional[int], date_from: date_type, date_to: date_type
    ) -> Tuple[Dict[str, int], int]:
        """驾驶舱状态分布（§四.8，D-7）→ `(by_status 恒五键, total)`。

        排除 archived；缺省键补 0（前端五灯/环图按固定键取值，缺键就是 undefined）。
        total 是五键之和，服务端算——前端不做加法。

        与 `daily_progress` 刻意不同：那是完成率分母（排除 note/archived），
        这是分布展示（含 note）——用途不同，两个 total 禁止互相对账。
        """
        rows = self._session.execute(
            select(Task.status, func.count())
            .where(
                Task.deleted_at.is_(None),
                Task.owner_id == owner_id,
                Task.status.in_(WORK_STATUSES),
                Task.work_date >= date_from,
                Task.work_date <= date_to,
            )
            .group_by(Task.status)
        ).all()
        counts = {status: 0 for status in WORK_STATUSES}
        for status, n in rows:
            counts[status] = int(n or 0)
        return counts, sum(counts.values())

    def daily_progress(
        self, owner_id: Optional[int], date_from: date_type, date_to: date_type
    ) -> List[Tuple[date_type, int, int]]:
        """按 `work_date` 分组的 `(日, total, done)`，分母排除 note/archived（§四.5）。

        一次分组查询同时供 `rate` / `prev_rate` / `trend` 三个消费者，于是
        「trend 每日值之和 == total」这条验收（§八.5）是**由构造保证**的，
        而不是靠两套 SQL 碰巧算得一样——旧周视图正是这么长歪的。

        分组键直接用 Date 列，不套 `func.date()`：那在 SQLite 上是字符串截断、
        在 PG 上是对 date 做无意义函数调用且挡住索引。

        口径说明：分子分母都用 `work_date` 归属而不是 `completed_at`。跨日完成是常态
        （昨天挂的活今天做完），若分子按完成时刻、分母按工作日，会出现**完成率 > 100%**。
        """
        rows = self._session.execute(
            select(
                Task.work_date,
                func.sum(case((Task.status.notin_(PROGRESS_EXCLUDED_STATUSES), 1), else_=0)),
                func.sum(case((Task.status == "done", 1), else_=0)),
            )
            .where(
                Task.deleted_at.is_(None),
                Task.owner_id == owner_id,
                Task.work_date >= date_from,
                Task.work_date <= date_to,
            )
            .group_by(Task.work_date)
            .order_by(Task.work_date.asc())
        ).all()
        return [(r[0], int(r[1] or 0), int(r[2] or 0)) for r in rows]

    def outcome_projection(
        self,
        owner_id: Optional[int],
        work_date: date_type,
        kinds: Sequence[str],
        *,
        limit: int = 5,
    ) -> Tuple[Dict[str, int], Dict[str, List[Task]]]:
        """成果计数与预览（§四.6）：M1 **不建 `outcomes` 表**，投影 `tasks.outcome_flags`。

        `json_extract` 是 SQLite 方言（PG 要写 `outcome_flags ->> 'k'`），M5 切库时这里是
        唯一要改的点。旧行 `outcome_flags IS NULL` 时 json_extract 返回 NULL，不等于 1，
        所以不参与计数——不需要额外护栏。

        counts 走一条聚合查询（**精确**），items 每类单独取前 limit 条（**预览**）。
        刻意不合并成「扫一批行在 Python 里分桶」：那会让 count 变成「被 limit 截断后的
        近似值」，而需求 10 的底线是数字必须真。
        """
        visible = [
            Task.deleted_at.is_(None),
            Task.owner_id == owner_id,
            Task.work_date == work_date,
        ]
        sums = {
            kind: func.sum(case((func.json_extract(Task.outcome_flags, f"$.{kind}") == 1, 1), else_=0)).label(
                f"n_{kind}"
            )
            for kind in kinds
        }
        row = self._session.execute(select(*sums.values()).where(*visible)).one()
        counts = {kind: int(getattr(row, f"n_{kind}") or 0) for kind in kinds}

        items: Dict[str, List[Task]] = {}
        for kind in kinds:
            stmt = (
                select(Task)
                .options(joinedload(Task.project))
                .where(*visible, func.json_extract(Task.outcome_flags, f"$.{kind}") == 1)
                .order_by(Task.id.desc())
                .limit(limit)
            )
            items[kind] = list(self._session.execute(stmt).unique().scalars().all())
        return counts, items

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
