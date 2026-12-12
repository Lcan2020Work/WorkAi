"""信息域仓储（M2-A）。

三张表同构（Baseline + 白名单 patch），差异只在模型与白名单——用一个基类收口，
免得三份 `get/create/patch/soft_delete` 各长各的。

分页统一用 **id 倒序 keyset**（id 自增单调，翻页稳定）：
- captures 收件箱按「最近记的优先」= id DESC 与 created_at DESC 同序；
- materials 同理；
- events 例外，按 start_at 正序走时间轴（游标仍用 id，见 `list_events` 注释）。

TD-36 标签并轨：materials 的 tags 不再是列，写路径先弹 tags 再经 `material_tags`
关联表落盘（`sync_tags`），关键字 LIKE 的 tags 走标签表 EXISTS 子查询。

契约见 docs/30-PRODUCT/信息管理.md §三、§十。
"""

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Capture, Event, Material, MaterialTag, Recurrence, Tag
from app.db.models.base import apply_patch, now_utc
from app.shared.tags import sync_row_tags

# 查询范围哨兵：区分「没传」与「明确传 None=不过滤」
_UNSET: Any = object()


class InfoRepository:
    """信息域通用仓储。子类只声明 model / 白名单 / LIKE 列。

    TD-36：带标签的子类额外声明三个钩子（tag_link_cls/tag_link_attr/tag_fk_attr），
    create/patch 会自动把 tags 从白名单流里弹出、改走关联表同步。
    """

    model: Any = None
    creatable: set = set()
    patchable: set = set()
    searchable: tuple = ()  # 关键字 LIKE 的列（title/body/tags 之类）
    # TD-36 标签钩子：None = 该域无标签
    tag_link_cls: Any = None  # 关联表模型（如 MaterialTag）
    tag_link_attr: str = ""  # 实体上的 relationship 名（如 material_tags）
    tag_fk_attr: str = ""  # 关联表中的本表 FK 列（如 material_id）

    def __init__(self, session: Session) -> None:
        self._session = session

    # ---------------- 读 ----------------
    def _owner_predicates(self, *, owner_id: Any = _UNSET, owner_ids: Any = _UNSET) -> List[Any]:
        """归属谓词：owner_ids=None 不过滤（all 范围）；空列表给恒假（绝不退化成不过滤）。"""
        preds: List[Any] = []
        if owner_id is not _UNSET:
            preds.append(self.model.owner_id == owner_id)
        if owner_ids is not _UNSET:
            if owner_ids is not None:
                ids = [int(i) for i in owner_ids]
                preds.append(self.model.owner_id.in_(ids) if ids else false())
        return preds

    def get(self, row_id: int, owner_id: Optional[int]) -> Optional[Any]:
        stmt = select(self.model).where(
            self.model.id == row_id,
            self.model.owner_id == owner_id,
            self.model.deleted_at.is_(None),
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_id(self, row_id: int) -> Optional[Any]:
        """不按归属过滤的单条（软删行也取不到）；范围判定在服务层做。"""
        stmt = select(self.model).where(
            self.model.id == row_id, self.model.deleted_at.is_(None)
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_client_uuid(self, client_uuid: str, owner_id: Optional[int]) -> Optional[Any]:
        """离线新建的服务端回映射键（与 Task.client_uuid 同口径）。"""
        if not client_uuid:
            return None
        stmt = (
            select(self.model)
            .where(
                self.model.client_uuid == client_uuid,
                self.model.owner_id == owner_id,
                self.model.deleted_at.is_(None),
            )
            .order_by(self.model.id.asc())
        )
        return self._session.execute(stmt).scalars().first()

    def _where(self, owner_ids: Optional[Sequence[int]], **filters: Any) -> List[Any]:
        where: List[Any] = [self.model.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        for name, value in filters.items():
            if value is None or value == "":
                continue
            column = getattr(self.model, name, None)
            if column is None:
                raise ValueError(f"{type(self).__name__} 不支持过滤字段：{name}")
            where.append(column == value)
        return where

    def _keyword_clause(self, keyword: str) -> Any:
        like = f"%{keyword}%"
        clauses: List[Any] = []
        for name in self.searchable:
            if name == "tags" and self.tag_link_cls is not None:
                clauses.append(self._tag_keyword_clause(like))
                continue
            clauses.append(getattr(self.model, name).like(like))
        return or_(*clauses)

    def _tag_keyword_clause(self, like: str) -> Any:
        """名字命中标签的 EXISTS 子查询（TD-36：tags 已不是列，不能直接 LIKE）。"""
        link = self.tag_link_cls
        return (
            select(1)
            .select_from(link)
            .join(Tag, Tag.id == link.tag_id)
            .where(getattr(link, self.tag_fk_attr) == self.model.id, Tag.name.like(like))
            .exists()
        )

    def list_page(
        self,
        owner_ids: Optional[Sequence[int]],
        *,
        cursor: Optional[int] = None,
        size: int = 50,
        keyword: Optional[str] = None,
        order_desc: bool = True,
        **filters: Any,
    ) -> Tuple[List[Any], Optional[int], int]:
        where = self._where(owner_ids, **filters)
        count_stmt = select(func.count()).select_from(self.model).where(*where)
        total = int(self._session.execute(count_stmt).scalar_one() or 0)

        stmt = select(self.model).where(*where)
        if keyword:
            stmt = stmt.where(self._keyword_clause(keyword.strip()))
        if cursor:
            if order_desc:
                stmt = stmt.where(self.model.id < cursor)
            else:
                stmt = stmt.where(self.model.id > cursor)
        stmt = stmt.order_by(
            self.model.id.desc() if order_desc else self.model.id.asc()
        ).limit(size)
        rows = list(self._session.execute(stmt).scalars().all())
        next_cursor = rows[-1].id if len(rows) == size else None
        return rows, next_cursor, total

    def count_between(
        self,
        owner_ids: Optional[Sequence[int]],
        start_utc: datetime,
        end_utc: datetime,
    ) -> int:
        """窗口内新增数（M3-F 资料沉评分项：materials / experience 共用）。

        窗口语义与 tasks.done_between 同款：`[start_utc, end_utc)` 半开区间，
        时间列用 `created_at`（naive UTC）——业务日边界由调用方用 clock 展开。
        """
        where: List[Any] = [
            self.model.deleted_at.is_(None),
            self.model.created_at >= start_utc,
            self.model.created_at < end_utc,
        ]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        count_stmt = select(func.count()).select_from(self.model).where(*where)
        return int(self._session.execute(count_stmt).scalar_one() or 0)

    # ---------------- 写 ----------------
    def create(self, owner_id: Optional[int], fields: Dict[str, Any]) -> Any:
        payload = {k: v for k, v in fields.items() if k in self.creatable and v is not None}
        # TD-36：tags 不是列，先弹出、建行后再经关联表落盘
        tags = payload.pop("tags", None)
        row = self.model(**payload)
        row.owner_id = owner_id
        self._session.add(row)
        self._session.flush()
        if tags and self.tag_link_cls is not None:
            self.sync_tags(row, tags)
        return row

    def patch(self, row: Any, patch: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(patch)
        # 语义与任务域一致：缺省/None=不动、[]=清空（tags 单独经关联表同步）
        tags = data.pop("tags", None)
        changed = apply_patch(row, data, self.patchable)
        if tags is not None and self.tag_link_cls is not None:
            before = {
                link.tag.name for link in getattr(row, self.tag_link_attr) if link.tag is not None
            }
            cleaned = self.sync_tags(row, tags)
            if set(cleaned) != before:
                changed["tags"] = cleaned
        if changed:
            row.version += 1
            self._session.flush()
        return changed

    # ---------------- 标签（TD-36） ----------------
    def sync_tags(self, row: Any, names: Optional[Sequence[str]]) -> List[str]:
        """全量覆盖式同步标签：与任务域共用 `app.shared.tags` 同一实现。"""
        return sync_row_tags(
            self._session, row, self.tag_link_attr, self.tag_link_cls, self.tag_fk_attr, names
        )

    def soft_delete(self, row: Any) -> None:
        row.deleted_at = now_utc()
        row.version += 1
        self._session.flush()


class CaptureRepository(InfoRepository):
    model = Capture
    creatable = {"kind", "content", "url", "status", "filed_as", "filed_ref", "source", "ext", "client_uuid"}
    # 状态机流转由服务层拦；仓储只管白名单（filed_as/filed_ref 属系统回填，也走 patch）
    patchable = {"content", "url", "status", "filed_as", "filed_ref", "ext"}
    searchable = ("content", "url")


class MaterialRepository(InfoRepository):
    model = Material
    # TD-36：tags 不再是列，写路径经 material_tags 关联表（与 TaskTag 同构）
    tag_link_cls = MaterialTag
    tag_link_attr = "material_tags"
    tag_fk_attr = "material_id"
    creatable = {
        "kind",
        "title",
        "url",
        "file_root_id",
        "rel_path",
        "body",
        "tags",
        "source",
        "status",
        "ext",
        "client_uuid",
    }
    # kind 创建后不可改（D-22）：不在 patchable 里，服务层再显式报 CAPTURE 类错误
    patchable = {"title", "url", "file_root_id", "rel_path", "body", "tags", "status", "ext"}
    searchable = ("title", "body", "tags")


class EventRepository(InfoRepository):
    model = Event
    creatable = {
        "title",
        "start_at",
        "end_at",
        "all_day",
        "location",
        "note",
        "task_id",
        "status",
        "ext",
        "client_uuid",
    }
    patchable = {"title", "start_at", "end_at", "all_day", "location", "note", "task_id", "status", "ext"}
    searchable = ("title", "location", "note")

    def list_in_window(
        self,
        owner_ids: Optional[Sequence[int]],
        *,
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        status: Optional[str] = None,
        keyword: Optional[str] = None,
        size: int = 200,
    ) -> Tuple[List[Event], int]:
        """时间窗查询（信息管理 §三.3）。

        「今日日程」的跨天谓词在服务层展开成
        `start_at < day_end AND (end_at IS NULL OR end_at > day_start)`，
        这里只负责「与窗口 [start_utc, end_utc) 有交集」的一般形式：
        `start_at < end_utc AND (end_at IS NULL OR end_at >= start_utc)`。
        时间轴按 start_at 正序，同刻按 id 兜底（排序确定，不靠侥幸）。
        """
        where: List[Any] = [Event.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        if end_utc is not None:
            where.append(Event.start_at < end_utc)
        if start_utc is not None:
            where.append(or_(Event.end_at.is_(None), Event.end_at > start_utc))
        if status:
            where.append(Event.status == status)
        if keyword:
            where.append(self._keyword_clause(keyword.strip()))
        stmt = select(Event).where(*where).order_by(Event.start_at.asc(), Event.id.asc()).limit(size)
        rows = list(self._session.execute(stmt).scalars().all())
        total = int(
            self._session.execute(
                select(func.count()).select_from(Event).where(*where)
            ).scalar_one()
            or 0
        )
        return rows, total

    # ── TD-37：系列 occurrence 维护 ─────────────────────────────────
    def occurrence_dates(self, recurrence_id: int, *, include_deleted: bool = True) -> set[date]:
        """该系列已存在的 occurrence_date。

        `include_deleted=True`（topup 口径）：软删行也算存在——单条删除不复活；
        `include_deleted=False`（改系列重生成口径）：软删行不挡重建。
        """
        where = [Event.recurrence_id == recurrence_id, Event.occurrence_date.is_not(None)]
        if not include_deleted:
            where.append(Event.deleted_at.is_(None))
        stmt = select(Event.occurrence_date).where(*where)
        return {d for (d,) in self._session.execute(stmt) if d is not None}

    def list_occurrences(
        self,
        recurrence_id: int,
        *,
        from_date: Optional[date] = None,
        statuses: Optional[Sequence[str]] = None,
    ) -> List[Event]:
        """系列 occurrence 行（未软删）；from_date 为本地日历日闭区间下界。"""
        where: List[Any] = [Event.recurrence_id == recurrence_id, Event.deleted_at.is_(None)]
        if from_date is not None:
            where.append(Event.occurrence_date >= from_date)
        if statuses:
            where.append(Event.status.in_(list(statuses)))
        stmt = select(Event).where(*where).order_by(Event.occurrence_date.asc(), Event.id.asc())
        return list(self._session.execute(stmt).scalars().all())

    def soft_delete_occurrences(
        self,
        recurrence_id: int,
        *,
        from_date: Optional[date] = None,
        statuses: Optional[Sequence[str]] = None,
    ) -> List[Event]:
        """批量软删（返回被删行；change_log 由服务层逐行记）。"""
        rows = self.list_occurrences(recurrence_id, from_date=from_date, statuses=statuses)
        for row in rows:
            self.soft_delete(row)
        return rows


class RecurrenceRepository(InfoRepository):
    model = Recurrence
    # 不进 sync 协议（离线置灰，D-19 同口径）：无 client_uuid 列
    creatable = {
        "title",
        "freq",
        "interval",
        "byweekday",
        "month_day",
        "start_at",
        "end_at",
        "all_day",
        "location",
        "note",
        "task_id",
        "until_date",
    }
    patchable = {
        "title",
        "freq",
        "interval",
        "byweekday",
        "month_day",
        "start_at",
        "end_at",
        "all_day",
        "location",
        "note",
        "task_id",
        "until_date",
    }
    searchable = ("title", "location", "note")

    def list_active(self) -> List[Recurrence]:
        """topup 作业口径：全部未软删规则（跨 owner，系统级维护）。"""
        stmt = (
            select(Recurrence).where(Recurrence.deleted_at.is_(None)).order_by(Recurrence.id.asc())
        )
        return list(self._session.execute(stmt).scalars().all())