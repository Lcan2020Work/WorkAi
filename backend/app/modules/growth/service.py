"""复盘与知识域用例服务（M3-A）：reviews / documents / experience。

与信息域同一条纪律（信息管理 §五）：
1. 写操作在同一事务内追加 change_log（review / experience 进 sync；documents 在线写进
   change_log 但**不进 sync**，D-24——变更流仍留痕，只是不参与离线合并）；
2. 白名单外字段丢弃，**不可变字段**显式报错（review/experience 的 kind 创建后不可改）；
3. 乐观锁 `base_version` 冲突落 `sync_conflicts`（独立事务，与任务域同款）；
4. 派生数据纪律（D-20）：document_versions / document_stats 不进 change_log。

关键口径：
- 复盘 `private` 正文仅作者可读（SECURITY §三 / M-06）：列表对非作者置空正文，
  单条读取对非作者直接 403（ForbiddenRead → 路由层转 denied 审计）；
- 月报惰性预生成（D-23）：`ensure_monthly_draft` 以唯一索引幂等，不做定时器；
- 每保存落一版（§3.2）：update 中 title/body 有变化 → 追加 version_no 快照；
- 分享短链（§六）：token_urlsafe(16) 不可枚举；view 按「IP+文档+日」去重，
  download/share 每次计数；只存 visitor_hash 不留 IP 明文。

契约见 docs/30-PRODUCT/知识库与度量.md。
"""

import logging
import secrets
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models import (
    EXPERIENCE_KINDS,
    EXPERIENCE_SOURCES,
    EXPERIENCE_STATUSES,
    REVIEW_KINDS,
    REVIEW_SECTION_KEYS,
    REVIEW_STATUSES,
    REVIEW_VISIBILITIES,
    Document,
    Experience,
    Review,
)
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.info.service import ForbiddenRead
from app.services import search_service

logger = logging.getLogger("workai.growth")

REVIEW = "review"
DOCUMENT = "document"
EXPERIENCE = "experience"

_LABELS = {REVIEW: "复盘", DOCUMENT: "文档", EXPERIENCE: "素材"}

# 列级 NOT NULL 而 base.NOT_NULLABLE 未覆盖的字段：patch 传 None 必须先报 400
_EXTRA_NOT_NULL = {
    REVIEW: set(),
    DOCUMENT: {"title"},
    EXPERIENCE: {"title"},
}


def _not_found(entity: str) -> NotFoundError:
    return NotFoundError(f"{_LABELS[entity]}不存在", code=f"{entity.upper()}_NOT_FOUND")


# ── 序列化 ──────────────────────────────────────────────────────────────
def serialize_review(row: Review, *, redacted: bool = False) -> dict:
    """redacted=True 用于非作者视角：sections/content 置空，只保留事实字段（M-06）。"""
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "kind": row.kind,
        "period_start": row.period_start.isoformat() if row.period_start else None,
        "period_end": row.period_end.isoformat() if row.period_end else None,
        "sections": None if redacted else (row.sections or None),
        "content": None if redacted else row.content,
        "visibility": row.visibility,
        "status": row.status,
        "source": row.source,
        # M4b：提交时刻（C 批周报批注状态机消费；draft/final 恒为 None）
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "body_visible": not redacted,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


def serialize_document(row: Document) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "title": row.title,
        "body": row.body,
        "parent_id": row.parent_id,
        "status": row.status,
        "tags": row.tags,
        "share_token": row.share_token,
        "published_at": row.published_at.isoformat() if row.published_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


def serialize_document_meta(row: Any) -> dict:
    """分类树节点的元信息（docs 列表项：无正文）。"""
    return {
        "id": row.id,
        "title": row.title,
        "parent_id": row.parent_id,
        "status": row.status,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_version(row: Any) -> dict:
    return {
        "version_no": row.version_no,
        "title": row.title,
        "body": row.body,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def serialize_experience(row: Experience) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "kind": row.kind,
        "title": row.title,
        "body": row.body,
        "tags": row.tags,
        "source": row.source,
        "source_ref": row.source_ref,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


_SERIALIZERS = {
    REVIEW: serialize_review,
    DOCUMENT: serialize_document,
    EXPERIENCE: serialize_experience,
}


# ── 通用读写（review / experience；document 有版本语义，单独实现）────────
def _record_conflict(
    uow: UnitOfWork,
    entity: str,
    row: Any,
    patch: dict,
    base_version: Optional[int],
    client_op_id: Optional[str],
    device_id: Optional[str],
) -> None:
    # 独立事务：紧接着抛 ConflictError，外层 UoW 回滚不能把冲突记录一起带走
    uow.conflicts.record_durable(
        entity_type=entity,
        entity_id=str(row.id),
        owner_id=row.owner_id,
        device_id=device_id,
        client_op_id=client_op_id,
        reason="version_mismatch",
        base_version=base_version,
        local_patch=patch,
        server_snapshot=_SERIALIZERS[entity](row),
    )


def _create(
    uow: UnitOfWork,
    entity: str,
    repo: Any,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    validate: Any,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    client_uuid = data.pop("client_uuid", None)
    if client_op_id and uow.changes.exists_op(client_op_id):
        existing = repo.get_by_client_uuid(client_uuid or "", owner_id)
        if existing is not None:
            logger.info("幂等命中，跳过重复创建 entity=%s client_op_id=%s", entity, client_op_id)
            return _SERIALIZERS[entity](existing)
    validate(data, creating=True, row=None)
    row = repo.create(owner_id, {**data, "client_uuid": client_uuid})
    uow.changes.record(
        entity,
        row.id,
        "create",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=_SERIALIZERS[entity](row),
        version_after=row.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    search_service.index_row(uow, entity, row)
    return _SERIALIZERS[entity](row)


def _update(
    uow: UnitOfWork,
    entity: str,
    repo: Any,
    owner_id: Optional[int],
    row_id: int,
    raw: Dict[str, Any],
    *,
    validate: Any,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    row = repo.get(row_id, owner_id)
    if row is None:
        raise _not_found(entity)
    patch = dict(raw)
    base_version = patch.pop("base_version", None)
    if client_op_id and uow.changes.exists_op(client_op_id):
        logger.info("幂等命中，跳过重复更新 entity=%s client_op_id=%s", entity, client_op_id)
        return _SERIALIZERS[entity](row)
    if base_version is not None and base_version != row.version:
        _record_conflict(uow, entity, row, patch, base_version, client_op_id, device_id)
        raise ConflictError(
            "该条已被其它端修改，请刷新后重试",
            code=f"{entity.upper()}_VERSION_CONFLICT",
            details={
                "entity": entity,
                "entity_id": row_id,
                "server_version": row.version,
                "base_version": base_version,
                "server": _SERIALIZERS[entity](row),
            },
        )
    for key, value in patch.items():
        if value is None and key in _EXTRA_NOT_NULL[entity]:
            raise ValidationError(
                f"字段 {key} 不允许清空", code=f"{entity.upper()}_FIELD_REQUIRED"
            )
    validate(patch, creating=False, row=row)
    changed = repo.patch(row, patch)
    if changed:
        uow.changes.record(
            entity,
            row.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch=changed,
            version_after=row.version,
            device_id=device_id,
            client_op_id=client_op_id,
        )
    search_service.index_row(uow, entity, row)
    return _SERIALIZERS[entity](row)


def _delete(
    uow: UnitOfWork,
    entity: str,
    repo: Any,
    owner_id: Optional[int],
    row_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    row = repo.get(row_id, owner_id)
    if row is None:
        raise _not_found(entity)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return
    snapshot = _SERIALIZERS[entity](row)
    repo.soft_delete(row)
    uow.changes.record(
        entity,
        row.id,
        "delete",
        owner_id=owner_id,
        actor_id=owner_id,
        # 墓碑只带摘要，正文不随变更流扩散（与任务域同款）
        patch={
            "title": snapshot.get("title") or (snapshot.get("content") or "")[:80],
            "summary_only": True,
        },
        version_after=row.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    search_service.drop_row(uow, entity, row.id)


def _read_one(
    uow: UnitOfWork, entity: str, scope: Optional[Sequence[int]], row_id: int
) -> Any:
    """单条读：不存在 404；越界抛 ForbiddenRead（路由层转 403 + denied）。"""
    row = (uow.reviews if entity == REVIEW else uow.experience).get_by_id(row_id)
    if row is None:
        raise _not_found(entity)
    if scope is not None and row.owner_id not in [int(i) for i in scope]:
        raise ForbiddenRead(entity)
    return row


# ── reviews（复盘）────────────────────────────────────────────────────
def _validate_review(patch: dict, *, creating: bool, row: Optional[Review] = None) -> None:
    kind = patch.get("kind")
    if kind is not None:
        if creating and kind not in REVIEW_KINDS:
            raise ValidationError(f"非法复盘档位：{kind}", code="REVIEW_KIND_INVALID")
        if not creating:
            # kind 不在 patchable 白名单里；显式报错好过静默忽略（§3.1）
            raise ValidationError("复盘档位创建后不可修改", code="REVIEW_KIND_IMMUTABLE")
    if creating:
        start, end = patch.get("period_start"), patch.get("period_end")
        if not isinstance(start, date) or not isinstance(end, date):
            raise ValidationError("复盘周期必填", code="REVIEW_PERIOD_REQUIRED")
        if end < start:
            raise ValidationError("复盘周期起止颠倒", code="REVIEW_PERIOD_INVALID")
        if patch.get("status", "draft") != "draft":
            raise ValidationError("复盘只能以草稿创建", code="REVIEW_STATUS_INVALID")
    sections = patch.get("sections")
    if sections is not None:
        if not isinstance(sections, dict):
            raise ValidationError("四栏必须是对象", code="REVIEW_SECTIONS_INVALID")
        unknown = set(sections) - set(REVIEW_SECTION_KEYS)
        if unknown:
            raise ValidationError(
                f"未知四栏键：{sorted(unknown)}", code="REVIEW_SECTIONS_INVALID"
            )
        patch["sections"] = {k: str(v or "") for k, v in sections.items()}
    status = patch.get("status")
    if status is not None:
        if status not in REVIEW_STATUSES:
            raise ValidationError(f"非法状态：{status}", code="REVIEW_STATUS_INVALID")
        if not creating and status in ("submitted", "reviewed") and (row is None or status != row.status):
            # M4b（§5.2）：提交/批注状态只能经 /reviews/{id}/submit 等专用路由迁移
            # （那里会同步写 submitted_at 并通知组长），普通 PATCH 一律拒绝
            raise ValidationError(
                "提交/已批注状态须由专用接口变更", code="REVIEW_STATUS_ROUTE_REQUIRED"
            )
        if not creating and row is not None and status != row.status:
            if row.status == "final" and status == "draft":
                # 状态单向 draft → final（D-27）：定稿后不回退草稿
                raise ConflictError(
                    "复盘定稿后不可回退草稿（D-27）",
                    code="REVIEW_STATUS_REGRESSION",
                    details={"status": row.status, "target": status},
                )
        if status == "final":
            content = patch.get("content", row.content if row is not None else None)
            if not (content or "").strip():
                raise ValidationError("定稿需要成稿内容", code="REVIEW_CONTENT_REQUIRED")
    visibility = patch.get("visibility")
    if visibility is not None and visibility not in REVIEW_VISIBILITIES:
        raise ValidationError(f"非法可见性：{visibility}", code="REVIEW_VISIBILITY_INVALID")


def list_reviews(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    viewer_id: Optional[int],
    *,
    kind: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    cursor: Optional[int] = None,
    size: int = 50,
) -> Tuple[List[dict], Optional[int], int]:
    rows, next_cursor, total = uow.reviews.list_page_in_range(
        scope, kind=kind, date_from=date_from, date_to=date_to, cursor=cursor, size=size
    )
    items = [
        serialize_review(
            r, redacted=(viewer_id is not None and r.owner_id != viewer_id and r.visibility == "private")
        )
        for r in rows
    ]
    return items, next_cursor, total


def get_review(uow: UnitOfWork, scope: Optional[Sequence[int]], viewer_id: int, review_id: int) -> dict:
    """单条读：非作者读 private 正文 → ForbiddenRead（M-06 允许 403 或正文置空，此处取 403）。"""
    row = uow.reviews.get_by_id(review_id)
    if row is None:
        raise _not_found(REVIEW)
    if scope is not None and row.owner_id not in [int(i) for i in scope]:
        raise ForbiddenRead(REVIEW)
    if row.owner_id != viewer_id and row.visibility == "private":
        raise ForbiddenRead(REVIEW)
    return serialize_review(row)


def create_review(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    source = data.get("source")
    data["source"] = source if source in ("manual", "auto") else "manual"
    return _create(
        uow,
        REVIEW,
        uow.reviews,
        owner_id,
        data,
        validate=_validate_review,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_review(
    uow: UnitOfWork,
    owner_id: Optional[int],
    review_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _update(
        uow,
        REVIEW,
        uow.reviews,
        owner_id,
        review_id,
        patch,
        validate=_validate_review,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_review(
    uow: UnitOfWork,
    owner_id: Optional[int],
    review_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    _delete(
        uow,
        REVIEW,
        uow.reviews,
        owner_id,
        review_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )


# ── 复盘草稿生成（M3-B 消费；月报惰性预生成 D-23）────────────────────
def period_of(kind: str, anchor: date) -> Tuple[date, date]:
    """周期展开（M3-C 报告生成共用）：day→当日、week→周一~周日、month→整月。"""
    if kind == "daily":
        return anchor, anchor
    if kind == "weekly":
        start = clock.week_start(anchor)
        return start, start + timedelta(days=6)
    start = anchor.replace(day=1)
    next_month = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
    return start, next_month - timedelta(days=1)


def _build_sections(
    uow: UnitOfWork, owner_id: Optional[int], period_start: date, period_end: date
) -> dict:
    """草稿只填事实骨架（§四）：完成任务 / 明日待办 / 一句话；improve 留空给用户。"""
    range_start, _ = clock.day_bounds_utc(period_start)
    _, range_end = clock.day_bounds_utc(period_end)
    done_count, done_tasks = uow.tasks.done_between(owner_id, range_start, range_end, limit=50)
    focus = uow.tasks.focus_between(owner_id, period_start, period_end)
    open_count, _, open_tasks = uow.tasks.open_until(owner_id, period_end, limit=20)
    done_line = "、".join(t.title for t in done_tasks[:20])
    todo_line = "、".join(t.title for t in open_tasks[:10])
    one_line = f"完成 {done_count} 项，专注 {focus} 分钟"
    if open_count:
        one_line += f"，待办 {open_count} 项"
    return {"done_right": done_line, "improve": "", "tomorrow": todo_line, "one_line": one_line}


def generate_draft(
    uow: UnitOfWork,
    owner_id: Optional[int],
    kind: str,
    period_start: Optional[date] = None,
    *,
    source: str = "manual",
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    """生成周期草稿；同周期已有稿则原样返回（幂等，不覆盖用户已写内容）。"""
    if kind not in REVIEW_KINDS:
        raise ValidationError(f"非法复盘档位：{kind}", code="REVIEW_KIND_INVALID")
    start, end = period_of(kind, period_start or clock.local_today())
    existing = uow.reviews.get_by_period(owner_id, kind, start)
    if existing is not None:
        return serialize_review(existing)
    data = {
        "kind": kind,
        "period_start": start,
        "period_end": end,
        "sections": _build_sections(uow, owner_id, start, end),
        "visibility": "private",
        "status": "draft",
        "source": source,
    }
    try:
        with uow.session.begin_nested():
            return _create(
                uow,
                REVIEW,
                uow.reviews,
                owner_id,
                data,
                validate=_validate_review,
                client_op_id=client_op_id,
                device_id=device_id,
            )
    except IntegrityError:
        # 并发撞唯一索引（D-23）：回读已生成的那篇，不假装失败
        row = uow.reviews.get_by_period(owner_id, kind, start)
        if row is None:
            raise
        return serialize_review(row)


def ensure_monthly_draft(
    uow: UnitOfWork, owner_id: Optional[int], anchor: Optional[date] = None
) -> Optional[dict]:
    """月报惰性预生成（D-23）：读取当月列表时兜底补草稿；已有则不动。"""
    start, _ = period_of("monthly", anchor or clock.local_today())
    return generate_draft(uow, owner_id, "monthly", start, source="auto")


# ── documents（知识库）────────────────────────────────────────────────
def _ensure_parent(
    uow: UnitOfWork, owner_id: Optional[int], parent_id: Optional[int], self_id: Optional[int] = None
) -> None:
    """父节点存在性 + 环路检查（自引用树；深链上限 50 防脏数据）。"""
    if parent_id is None:
        return
    if self_id is not None and parent_id == self_id:
        raise ValidationError("不能挂到自己下面", code="DOCUMENT_PARENT_CYCLE")
    seen = set()
    current: Optional[int] = parent_id
    for _ in range(50):
        if current is None:
            return
        if current in seen:
            raise ValidationError("分类树存在环路", code="DOCUMENT_PARENT_CYCLE")
        seen.add(current)
        parent = uow.documents.get(current, owner_id)
        if parent is None:
            raise NotFoundError("父节点不存在", code="DOCUMENT_PARENT_NOT_FOUND")
        if self_id is not None and parent.id == self_id:
            raise ValidationError("不能挂到自己的子节点下", code="DOCUMENT_PARENT_CYCLE")
        current = parent.parent_id
    raise ValidationError("分类树层级过深", code="DOCUMENT_TREE_TOO_DEEP")


def list_documents(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    *,
    status: Optional[str] = None,
    parent_id: Any = ...,
    keyword: Optional[str] = None,
    cursor: Optional[int] = None,
    size: int = 50,
) -> Tuple[List[dict], Optional[int], int]:
    kwargs: Dict[str, Any] = {}
    if parent_id is not ...:
        kwargs["parent_id"] = parent_id
    rows, next_cursor, total = uow.documents.list_page_docs(
        scope, status=status, keyword=keyword, cursor=cursor, size=size, **kwargs
    )
    return [serialize_document(r) for r in rows], next_cursor, total


def document_tree(uow: UnitOfWork, scope: Optional[Sequence[int]]) -> List[dict]:
    return [serialize_document_meta(r) for r in uow.documents.list_meta(scope)]


def get_document(uow: UnitOfWork, scope: Optional[Sequence[int]], document_id: int) -> dict:
    row = uow.documents.get_by_id(document_id)
    if row is None:
        raise _not_found(DOCUMENT)
    if scope is not None and row.owner_id not in [int(i) for i in scope]:
        raise ForbiddenRead(DOCUMENT)
    return serialize_document(row)


def create_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    device_id: Optional[str] = None,
) -> dict:
    data = {k: v for k, v in raw.items() if k in uow.documents.creatable and v is not None}
    title = str(data.get("title") or "").strip()
    if not title:
        raise ValidationError("文档标题不能为空", code="DOCUMENT_TITLE_REQUIRED")
    _ensure_parent(uow, owner_id, data.get("parent_id"))
    row = uow.documents.create(owner_id, {**data, "title": title})
    uow.changes.record(
        DOCUMENT,
        row.id,
        "create",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=serialize_document(row),
        version_after=row.version,
        device_id=device_id,
    )
    uow.documents.add_version(row.id, owner_id, row.title, row.body or "", 1)
    search_service.index_row(uow, DOCUMENT, row)
    return serialize_document(row)


def update_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    document_id: int,
    patch: Dict[str, Any],
    *,
    device_id: Optional[str] = None,
) -> dict:
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    data = dict(patch)
    base_version = data.pop("base_version", None)
    if base_version is not None and base_version != row.version:
        _record_conflict(uow, DOCUMENT, row, data, base_version, None, device_id)
        raise ConflictError(
            "该文档已被其它端修改，请刷新后重试",
            code="DOCUMENT_VERSION_CONFLICT",
            details={
                "entity": DOCUMENT,
                "entity_id": document_id,
                "server_version": row.version,
                "base_version": base_version,
                "server": serialize_document(row),
            },
        )
    if "title" in data:
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValidationError("文档标题不能为空", code="DOCUMENT_TITLE_REQUIRED")
        data["title"] = title
    if "parent_id" in data:
        _ensure_parent(uow, owner_id, data.get("parent_id"), self_id=row.id)
    changed = uow.documents.patch(row, data)
    if changed:
        uow.changes.record(
            DOCUMENT,
            row.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch=changed,
            version_after=row.version,
            device_id=device_id,
        )
        if any(key in changed for key in ("title", "body")):
            # 每保存落一版（§3.2）：快照存**保存后**的内容
            uow.documents.add_version(
                row.id, owner_id, row.title, row.body or "", uow.documents.next_version_no(row.id)
            )
    search_service.index_row(uow, DOCUMENT, row)
    return serialize_document(row)


def delete_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    document_id: int,
    *,
    device_id: Optional[str] = None,
) -> None:
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    snapshot = serialize_document(row)
    uow.documents.soft_delete(row)
    uow.changes.record(
        DOCUMENT,
        row.id,
        "delete",
        owner_id=owner_id,
        actor_id=owner_id,
        patch={"title": snapshot.get("title"), "summary_only": True},
        version_after=row.version,
        device_id=device_id,
    )
    search_service.drop_row(uow, DOCUMENT, row.id)


def list_document_versions(
    uow: UnitOfWork, owner_id: Optional[int], document_id: int
) -> List[dict]:
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    return [serialize_version(v) for v in uow.documents.list_versions(document_id)]


def rollback_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    document_id: int,
    version_no: int,
    *,
    device_id: Optional[str] = None,
) -> dict:
    """回滚 = 旧版内容写回主档（再落一版新快照），历史版本不删（§3.2）。"""
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    version = uow.documents.get_version(document_id, version_no)
    if version is None:
        raise NotFoundError("目标版本不存在", code="DOCUMENT_VERSION_NOT_FOUND")
    return update_document(
        uow, owner_id, document_id, {"title": version.title, "body": version.body}, device_id=device_id
    )


def publish_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    document_id: int,
    *,
    device_id: Optional[str] = None,
) -> dict:
    """发布：token 已存在则复用（旧链接继续有效）；每次发布动作计 share+1（§六）。"""
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    token = row.share_token or secrets.token_urlsafe(16)  # 22 字符，122bit 不可枚举
    if row.status != "published" or row.share_token is None:
        row.status = "published"
        uow.documents.set_share(row, token, row.published_at or now_utc())
        uow.changes.record(
            DOCUMENT,
            row.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch={"status": "published", "share_token": token},
            version_after=row.version,
            device_id=device_id,
        )
    uow.documents.add_stat(row.id, owner_id, "share")
    return serialize_document(row)


def unpublish_document(
    uow: UnitOfWork,
    owner_id: Optional[int],
    document_id: int,
    *,
    device_id: Optional[str] = None,
) -> dict:
    """撤销：token 置空 + 回 draft，已发出的旧链立即 404（§六）。"""
    row = uow.documents.get(document_id, owner_id)
    if row is None:
        raise _not_found(DOCUMENT)
    if row.share_token is not None or row.status == "published":
        row.status = "draft"
        uow.documents.set_share(row, None, None)
        uow.changes.record(
            DOCUMENT,
            row.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch={"status": "draft", "share_token": None},
            version_after=row.version,
            device_id=device_id,
        )
    return serialize_document(row)


def get_public_document(uow: UnitOfWork, token: str) -> Tuple[Any, dict]:
    """公开面读取（匿名）：只返回展示字段，不含 owner_id / 内部 id（§六）。"""
    row = uow.documents.get_by_share_token(token)
    if row is None or row.status != "published":
        raise NotFoundError("分享链接不存在或已撤销", code="DOCUMENT_SHARE_NOT_FOUND")
    author = None
    if row.owner_id is not None:
        from sqlalchemy import select as _select

        from app.db.models import User

        author_row = uow.session.execute(
            _select(User.username).where(User.id == row.owner_id)
        ).scalar_one_or_none()
        author = author_row
    data = {
        "title": row.title,
        "body": row.body,
        "published_at": row.published_at.isoformat() if row.published_at else None,
        "author": author,
    }
    return row, data


def record_view(uow: UnitOfWork, document: Any, visitor_hash: str) -> None:
    """view 计数（同 IP + 同文档 + 同日去重，§3.3）。"""
    day_start, day_end = clock.day_bounds_utc(clock.local_today())
    if uow.documents.count_views_between(document.id, visitor_hash, day_start, day_end):
        return
    uow.documents.add_stat(document.id, document.owner_id, "view", visitor_hash=visitor_hash)


def record_download(uow: UnitOfWork, document: Any, visitor_hash: Optional[str] = None) -> None:
    """download 每次 +1（§3.3）。"""
    uow.documents.add_stat(document.id, document.owner_id, "download", visitor_hash=visitor_hash)


def stats_summary(uow: UnitOfWork, scope: Optional[Sequence[int]]) -> dict:
    """个人计数卡（M3-F 消费）：按 kind 聚合。"""
    return uow.documents.counts_by_kind(scope)


# ── experience（经验素材）─────────────────────────────────────────────
def _validate_experience(patch: dict, *, creating: bool, row: Optional[Experience] = None) -> None:
    kind = patch.get("kind")
    if kind is not None:
        if creating and kind not in EXPERIENCE_KINDS:
            raise ValidationError(f"非法素材类型：{kind}", code="EXPERIENCE_KIND_INVALID")
        if not creating:
            # kind 创建后不可改（换类 = 新建 + 归档旧行，D-22 同口径）
            raise ValidationError("素材类型创建后不可修改", code="EXPERIENCE_KIND_IMMUTABLE")
    if "title" in patch:
        title = str(patch.get("title") or "").strip()
        if not title:
            raise ValidationError("素材标题不能为空", code="EXPERIENCE_TITLE_REQUIRED")
        patch["title"] = title
    status = patch.get("status")
    if status is not None and status not in EXPERIENCE_STATUSES:
        raise ValidationError(f"非法状态：{status}", code="EXPERIENCE_STATUS_INVALID")
    source = patch.get("source")
    if source is not None and source not in EXPERIENCE_SOURCES:
        raise ValidationError(f"非法来源：{source}", code="EXPERIENCE_SOURCE_INVALID")


def list_experience(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    *,
    kind: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    cursor: Optional[int] = None,
    size: int = 50,
) -> Tuple[List[dict], Optional[int], int]:
    rows, next_cursor, total = uow.experience.list_page(
        scope, kind=kind, status=status, keyword=keyword, cursor=cursor, size=size
    )
    return [serialize_experience(r) for r in rows], next_cursor, total


def get_experience(
    uow: UnitOfWork, scope: Optional[Sequence[int]], experience_id: int
) -> dict:
    return serialize_experience(_read_one(uow, EXPERIENCE, scope, experience_id))


def create_experience(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    source = data.get("source")
    data["source"] = source if source in EXPERIENCE_SOURCES else "manual"
    return _create(
        uow,
        EXPERIENCE,
        uow.experience,
        owner_id,
        data,
        validate=_validate_experience,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_experience(
    uow: UnitOfWork,
    owner_id: Optional[int],
    experience_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _update(
        uow,
        EXPERIENCE,
        uow.experience,
        owner_id,
        experience_id,
        patch,
        validate=_validate_experience,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_experience(
    uow: UnitOfWork,
    owner_id: Optional[int],
    experience_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    _delete(
        uow,
        EXPERIENCE,
        uow.experience,
        owner_id,
        experience_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )