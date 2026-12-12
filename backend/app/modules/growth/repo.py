"""复盘与知识域仓储（M3-A）。

三张实体表（reviews / documents / experience）与 info.repo 同构（Baseline + 白名单
patch，分页统一 id 倒序 keyset）；documents 额外承载**版本快照**与**计数事件**的
最小操作——两者都是派生/历史数据，不进 change_log（D-20 同纪律）。

契约见 docs/30-PRODUCT/知识库与度量.md §三。
"""

from datetime import date, datetime
from typing import Any, List, Optional, Sequence, Tuple

from sqlalchemy import func, select

from app.db.models import (
    Document,
    DocumentStat,
    DocumentTag,
    DocumentVersion,
    Experience,
    ExperienceTag,
    RankingSnapshot,
    Review,
)
from app.db.models.base import now_utc
from app.modules.info.repo import InfoRepository

# 查询范围哨兵：区分「没传 parent_id」与「明确传 None=只看根节点」
_UNSET: Any = object()


class ReviewRepository(InfoRepository):
    model = Review
    creatable = {
        "kind",
        "period_start",
        "period_end",
        "sections",
        "content",
        "visibility",
        "status",
        "source",
        "ext",
        "client_uuid",
    }
    # kind 创建后不可改（不在白名单，服务层显式报错）
    patchable = {"sections", "content", "visibility", "status", "ext"}
    searchable = ("content",)

    def get_by_period(self, owner_id: Optional[int], kind: str, period_start: date) -> Optional[Review]:
        """一周期一篇的读取入口（D-23 惰性预生成的幂等前提）。"""
        stmt = select(Review).where(
            Review.owner_id == owner_id,
            Review.kind == kind,
            Review.period_start == period_start,
            Review.deleted_at.is_(None),
        )
        return self._session.execute(stmt).scalars().first()

    def list_page_in_range(
        self,
        owner_ids: Optional[Sequence[int]],
        *,
        kind: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        cursor: Optional[int] = None,
        size: int = 50,
    ) -> Tuple[List[Review], Optional[int], int]:
        """周期过滤分页：`period_start` 落在 [date_from, date_to] 内（含端点）。"""
        where: List[Any] = [Review.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        if kind:
            where.append(Review.kind == kind)
        if date_from is not None:
            where.append(Review.period_start >= date_from)
        if date_to is not None:
            where.append(Review.period_start <= date_to)
        total = int(
            self._session.execute(select(func.count()).select_from(Review).where(*where)).scalar_one()
            or 0
        )
        stmt = select(Review).where(*where)
        if cursor:
            stmt = stmt.where(Review.id < cursor)
        stmt = stmt.order_by(Review.id.desc()).limit(size)
        rows = list(self._session.execute(stmt).scalars().all())
        next_cursor = rows[-1].id if len(rows) == size else None
        return rows, next_cursor, total

    def owners_with_daily_final(self, owner_ids: Optional[Sequence[int]], day: date) -> set:
        """看板用：今日 daily 复盘已「成稿」的成员集合（M4b-C §5.1）。

        成稿判定 = `status ∈ final/submitted/reviewed`：定稿即视为写了复盘，
        不必等提交（18:30 提醒与看板徽章同一口径）。范围经 `_owner_predicates`
        一层过滤，不写第二条范围逻辑。
        """
        where: List[Any] = [
            Review.deleted_at.is_(None),
            Review.kind == "daily",
            Review.period_start == day,
            Review.status.in_(("final", "submitted", "reviewed")),
        ]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        stmt = select(Review.owner_id).where(*where)
        return {int(uid) for uid in self._session.execute(stmt).scalars() if uid is not None}

    def count_final_between(self, owner_id: Optional[int], start: date, end: date) -> int:
        """周期内定稿数（M3-F 评分项 output 的 finals；period_start 含端点）。"""
        stmt = select(func.count()).select_from(Review).where(
            Review.owner_id == owner_id,
            Review.deleted_at.is_(None),
            Review.status == "final",
            Review.period_start >= start,
            Review.period_start <= end,
        )
        return int(self._session.execute(stmt).scalar_one() or 0)


class DocumentRepository(InfoRepository):
    model = Document
    # TD-36：tags 不再是列，写路径经 document_tags 关联表（与 TaskTag 同构）
    tag_link_cls = DocumentTag
    tag_link_attr = "document_tags"
    tag_fk_attr = "document_id"
    # share_token / published_at / status 不走客户端白名单：发布/撤销是领域动作（服务层直写），
    # 避免 PATCH status='draft' 留下仍可枚举的 share_token 半状态
    creatable = {"title", "body", "parent_id", "tags", "ext"}
    patchable = {"title", "body", "parent_id", "tags", "ext"}
    searchable = ("title", "body", "tags")

    # ---------- 树与普通分页 ----------
    def list_page_docs(
        self,
        owner_ids: Optional[Sequence[int]],
        *,
        status: Optional[str] = None,
        parent_id: Any = _UNSET,
        keyword: Optional[str] = None,
        cursor: Optional[int] = None,
        size: int = 50,
    ) -> Tuple[List[Document], Optional[int], int]:
        where: List[Any] = [Document.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        if status:
            where.append(Document.status == status)
        if parent_id is not _UNSET:
            where.append(
                Document.parent_id.is_(None) if parent_id is None else Document.parent_id == parent_id
            )
        if keyword:
            where.append(self._keyword_clause(keyword.strip()))
        total = int(
            self._session.execute(select(func.count()).select_from(Document).where(*where)).scalar_one()
            or 0
        )
        stmt = select(Document).where(*where)
        if cursor:
            stmt = stmt.where(Document.id < cursor)
        stmt = stmt.order_by(Document.id.desc()).limit(size)
        rows = list(self._session.execute(stmt).scalars().all())
        next_cursor = rows[-1].id if len(rows) == size else None
        return rows, next_cursor, total

    def list_meta(self, owner_ids: Optional[Sequence[int]], *, limit: int = 500) -> List[Any]:
        """分类树元信息（只取 id/title/parent_id/status/updated_at，正文不随树下发）。"""
        where: List[Any] = [Document.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        stmt = (
            select(Document.id, Document.title, Document.parent_id, Document.status, Document.updated_at)
            .where(*where)
            .order_by(Document.updated_at.desc(), Document.id.desc())
            .limit(limit)
        )
        return [row for row in self._session.execute(stmt).all()]

    def get_by_share_token(self, token: str) -> Optional[Document]:
        stmt = select(Document).where(
            Document.share_token == token, Document.deleted_at.is_(None)
        )
        return self._session.execute(stmt).scalars().first()

    def set_share(self, row: Document, token: Optional[str], published_at: Optional[datetime]) -> None:
        """发布/撤销共用：只写分享列 + version+1（status 由调用方先赋值，一次 flush 落盘）。"""
        row.share_token = token
        row.published_at = published_at
        row.version += 1
        self._session.flush()

    # ---------- 版本快照 ----------
    def next_version_no(self, document_id: int) -> int:
        current = self._session.execute(
            select(func.max(DocumentVersion.version_no)).where(
                DocumentVersion.document_id == document_id
            )
        ).scalar_one()
        return int(current or 0) + 1

    def add_version(
        self, document_id: int, owner_id: Optional[int], title: str, body: str, version_no: int
    ) -> DocumentVersion:
        row = DocumentVersion(
            document_id=document_id,
            owner_id=owner_id,
            title=title,
            body=body,
            version_no=version_no,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def list_versions(self, document_id: int) -> List[DocumentVersion]:
        stmt = (
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.desc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def get_version(self, document_id: int, version_no: int) -> Optional[DocumentVersion]:
        stmt = select(DocumentVersion).where(
            DocumentVersion.document_id == document_id,
            DocumentVersion.version_no == version_no,
        )
        return self._session.execute(stmt).scalars().first()

    # ---------- 计数事件（派生数据） ----------
    def add_stat(
        self,
        document_id: int,
        owner_id: Optional[int],
        kind: str,
        *,
        visitor_hash: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
    ) -> DocumentStat:
        row = DocumentStat(
            document_id=document_id,
            owner_id=owner_id,
            kind=kind,
            visitor_hash=visitor_hash,
            occurred_at=occurred_at or now_utc(),
        )
        self._session.add(row)
        self._session.flush()
        return row

    def count_views_between(
        self, document_id: int, visitor_hash: str, start_utc: datetime, end_utc: datetime
    ) -> int:
        """同 IP + 同文档 + 同日的 view 去重查询（§3.3）。"""
        return int(
            self._session.execute(
                select(func.count())
                .select_from(DocumentStat)
                .where(
                    DocumentStat.document_id == document_id,
                    DocumentStat.kind == "view",
                    DocumentStat.visitor_hash == visitor_hash,
                    DocumentStat.occurred_at >= start_utc,
                    DocumentStat.occurred_at < end_utc,
                )
            ).scalar_one()
            or 0
        )

    def counts_by_kind(self, owner_ids: Optional[Sequence[int]]) -> dict:
        """按 kind 聚合计数（个人卡 / 排名用；M3-F 消费，先建查询口径）。"""
        stmt = select(DocumentStat.kind, func.count()).group_by(DocumentStat.kind)
        if owner_ids is not None:
            ids = [int(i) for i in owner_ids]
            if not ids:
                return {}
            stmt = stmt.where(DocumentStat.owner_id.in_(ids))
        return {kind: int(n or 0) for kind, n in self._session.execute(stmt).all()}

    def count_created_between(
        self, owner_ids: Optional[Sequence[int]], start_utc: datetime, end_utc: datetime
    ) -> int:
        """周期内新建文档数（M3-F 评分项 output 的 docs）。"""
        where: List[Any] = [
            Document.deleted_at.is_(None),
            Document.created_at >= start_utc,
            Document.created_at < end_utc,
        ]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        stmt = select(func.count()).select_from(Document).where(*where)
        return int(self._session.execute(stmt).scalar_one() or 0)

    def kind_counts_between(
        self, owner_ids: Optional[Sequence[int]], start_utc: datetime, end_utc: datetime
    ) -> dict:
        """周期内 view/download/share 事件数（M3-F 评分项 views / share）。"""
        where: List[Any] = [
            DocumentStat.occurred_at >= start_utc,
            DocumentStat.occurred_at < end_utc,
        ]
        if owner_ids is not None:
            ids = [int(i) for i in owner_ids]
            if not ids:
                return {}
            where.append(DocumentStat.owner_id.in_(ids))
        stmt = (
            select(DocumentStat.kind, func.count())
            .where(*where)
            .group_by(DocumentStat.kind)
        )
        return {kind: int(n or 0) for kind, n in self._session.execute(stmt).all()}

    def top_documents(self, owner_ids: Optional[Sequence[int]], *, limit: int = 5) -> List[dict]:
        """个人计数卡的 Top 内容（按 view 降序，再按总事件降序、id 升序）。"""
        where: List[Any] = [Document.deleted_at.is_(None)]
        where.extend(self._owner_predicates(owner_ids=owner_ids))
        stmt = (
            select(Document.id, Document.title, DocumentStat.kind, func.count())
            .join(Document, Document.id == DocumentStat.document_id)
            .where(*where)
            .group_by(Document.id, Document.title, DocumentStat.kind)
        )
        agg: dict = {}
        for doc_id, title, kind, n in self._session.execute(stmt).all():
            row = agg.setdefault(
                int(doc_id),
                {"id": int(doc_id), "title": title or "未命名", "views": 0, "downloads": 0, "shares": 0},
            )
            if kind == "view":
                row["views"] = int(n or 0)
            elif kind == "download":
                row["downloads"] = int(n or 0)
            elif kind == "share":
                row["shares"] = int(n or 0)
        ordered = sorted(
            agg.values(),
            key=lambda r: (-r["views"], -(r["downloads"] + r["shares"]), r["id"]),
        )
        return ordered[:limit]


class ExperienceRepository(InfoRepository):
    model = Experience
    # TD-36：tags 不再是列，写路径经 experience_tags 关联表（与 TaskTag 同构）
    tag_link_cls = ExperienceTag
    tag_link_attr = "experience_tags"
    tag_fk_attr = "experience_id"
    creatable = {
        "kind",
        "title",
        "body",
        "tags",
        "source",
        "source_ref",
        "status",
        "ext",
        "client_uuid",
    }
    patchable = {"title", "body", "tags", "status", "ext"}
    searchable = ("title", "body", "tags")


class RankingRepository:
    """评分卡快照（M3-F）：派生数据，**不写 change_log**、可重算（D-26/TD-40）。

    唯一键 (owner_id, period, period_start) 是 upsert 的幂等前提：同周期重复
    计算只刷新分数与 computed_at，weights 随当次配置留痕。
    """

    def __init__(self, session: Any) -> None:
        self._session = session

    def get(
        self, owner_id: Optional[int], period: str, period_start: date
    ) -> Optional[RankingSnapshot]:
        stmt = select(RankingSnapshot).where(
            RankingSnapshot.owner_id == owner_id,
            RankingSnapshot.period == period,
            RankingSnapshot.period_start == period_start,
        )
        return self._session.execute(stmt).scalars().first()

    def upsert(
        self,
        owner_id: Optional[int],
        period: str,
        period_start: date,
        period_end: date,
        scores: dict,
        weights: dict,
        total: float,
    ) -> RankingSnapshot:
        row = self.get(owner_id, period, period_start)
        if row is None:
            row = RankingSnapshot(
                owner_id=owner_id,
                period=period,
                period_start=period_start,
                period_end=period_end,
            )
            self._session.add(row)
        row.scores = scores
        row.weights = weights
        row.total = float(total)
        row.computed_at = now_utc()
        self._session.flush()
        return row