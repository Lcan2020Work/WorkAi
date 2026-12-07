"""信息域用例服务（M2-A）：captures / materials / events。

与任务域同一条纪律：写操作在**同一事务**内追加 change_log（UoW 提交），
实体 + 变更流不错位（PRINCIPLES §二.3）。

三件事在这里收口：
1. 白名单外字段一律丢弃（仓储 patchable），但**不可变字段**显式报错而不是静默忽略
   （`kind` 不可改：capture 换类型=丢弃重记，material 换类型=新建 + 归档旧行，D-22）；
2. 乐观锁 `base_version` 冲突落 `sync_conflicts`（独立事务，与任务域同款）；
3. `capture` 状态机单向（D-18）：`pending → filed | discarded`，回退 409。

跨实体动作（转任务 / 转资料）是 REST 端点、**不进同步协议**（D-19）：离线时按钮置灰，
不做半吊子本地模拟——它们创建的是另一张表的行，与 outbox 合并语义冲突。
"""

import logging
from datetime import date as date_type
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from app.core import clock
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models import (
    CAPTURE_KINDS,
    CAPTURE_STATUSES,
    EVENT_STATUSES,
    MATERIAL_KINDS,
    MATERIAL_STATUSES,
    Capture,
    Event,
    Material,
)
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service
from app.services import search_service

logger = logging.getLogger("workai.info")

CAPTURE = "capture"
MATERIAL = "material"
EVENT = "event"

# 列级 NOT NULL 而 base.NOT_NULLABLE 未覆盖的字段：patch 传 None 必须先报 400，
# 而不是交给 SQLite 撞 IntegrityError（那是 500，客户端还会盲重试）
_EXTRA_NOT_NULL = {
    CAPTURE: {"content"},
    MATERIAL: {"title"},
    EVENT: {"start_at"},
}

# capture 状态机（D-18）：单向流转表，空元组 = 终态
_TRANSITIONS = {
    "pending": ("filed", "discarded"),
    "filed": (),
    "discarded": (),
}

# 单条越界读：服务层只抛这个，路由层转 403 + denied 审计（服务层不依赖 actor）
FORBIDDEN = {"capture": "CAPTURE", "material": "MATERIAL", "event": "EVENT"}


class ForbiddenRead(Exception):
    def __init__(self, entity: str) -> None:
        super().__init__(entity)
        self.entity = entity


def _utc_naive(moment: datetime) -> datetime:
    """aware ISO（带 Z）→ naive UTC；库内约定见 ADR-011。"""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _first_line(text: Optional[str], limit: int = 300) -> str:
    for line in (text or "").splitlines():
        clean = line.strip()
        if clean:
            return clean[:limit]
    return ""


def _not_found(entity: str) -> NotFoundError:
    label = {"capture": "灵感", "material": "资料", "event": "日程"}[entity]
    return NotFoundError(f"{label}不存在", code=f"{entity.upper()}_NOT_FOUND")


# ── 序列化 ──────────────────────────────────────────────────────────────
def serialize_capture(row: Capture) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "kind": row.kind,
        "content": row.content,
        "url": row.url,
        "status": row.status,
        "filed_as": row.filed_as,
        "filed_ref": row.filed_ref,
        "source": row.source,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


def serialize_material(row: Material) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "kind": row.kind,
        "title": row.title,
        "url": row.url,
        "file_root_id": row.file_root_id,
        "rel_path": row.rel_path,
        "body": row.body,
        "tags": row.tags,
        "source": row.source,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


def serialize_event(row: Event) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "title": row.title,
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "end_at": row.end_at.isoformat() if row.end_at else None,
        "all_day": bool(row.all_day),
        "location": row.location,
        "note": row.note,
        "task_id": row.task_id,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": row.version,
    }


_SERIALIZERS = {CAPTURE: serialize_capture, MATERIAL: serialize_material, EVENT: serialize_event}


# ── 通用读写 ────────────────────────────────────────────────────────────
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


def _read_one(uow: UnitOfWork, entity: str, repo: Any, scope: Optional[Sequence[int]], row_id: int) -> dict:
    """单条读：不存在 404；越界抛 ForbiddenRead（路由层转 403 + denied）。"""
    row = repo.get_by_id(row_id)
    if row is None:
        raise _not_found(entity)
    if scope is not None and row.owner_id not in [int(i) for i in scope]:
        raise ForbiddenRead(entity)
    return _SERIALIZERS[entity](row)


# ── captures ────────────────────────────────────────────────────────────
def list_captures(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    *,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    keyword: Optional[str] = None,
    cursor: Optional[int] = None,
    size: int = 50,
) -> tuple:
    rows, next_cursor, total = uow.captures.list_page(
        scope, status=status, kind=kind, keyword=keyword, cursor=cursor, size=size
    )
    return [serialize_capture(r) for r in rows], next_cursor, total


def get_capture(uow: UnitOfWork, scope: Optional[Sequence[int]], capture_id: int) -> dict:
    return _read_one(uow, CAPTURE, uow.captures, scope, capture_id)


def _validate_capture(patch: dict, *, creating: bool, row: Optional[Capture] = None) -> None:
    kind = patch.get("kind")
    if kind is not None:
        if creating and kind not in CAPTURE_KINDS:
            raise ValidationError(f"非法灵感类型：{kind}", code="CAPTURE_KIND_INVALID")
        if not creating:
            # kind 不在 patchable 白名单里；显式报错好过静默忽略（§三.1）
            raise ValidationError("灵感类型创建后不可修改", code="CAPTURE_KIND_IMMUTABLE")
    if "content" in patch:
        content = str(patch.get("content") or "").strip()
        if not content:
            raise ValidationError("灵感内容不能为空", code="CAPTURE_CONTENT_REQUIRED")
        patch["content"] = content
    status = patch.get("status")
    if status is not None:
        if status not in CAPTURE_STATUSES:
            raise ValidationError(f"非法状态：{status}", code="CAPTURE_STATUS_INVALID")
        if not creating and row is not None and status != row.status:
            if status not in _TRANSITIONS.get(row.status, ()):
                raise ConflictError(
                    f"状态不能从 {row.status} 变为 {status}（单向流转，D-18）",
                    code="CAPTURE_ALREADY_FILED" if row.status != "pending" else "CAPTURE_STATUS_INVALID",
                    details={"status": row.status, "target": status},
                )


def create_capture(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    source = data.get("source")
    data["source"] = source if source in ("manual", "hotkey", "quickcard") else "manual"
    return _create(
        uow,
        CAPTURE,
        uow.captures,
        owner_id,
        data,
        validate=_validate_capture,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_capture(
    uow: UnitOfWork,
    owner_id: Optional[int],
    capture_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _update(
        uow,
        CAPTURE,
        uow.captures,
        owner_id,
        capture_id,
        patch,
        validate=_validate_capture,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_capture(
    uow: UnitOfWork,
    owner_id: Optional[int],
    capture_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    _delete(
        uow,
        CAPTURE,
        uow.captures,
        owner_id,
        capture_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def discard_capture(
    uow: UnitOfWork,
    owner_id: Optional[int],
    capture_id: int,
    *,
    device_id: Optional[str] = None,
) -> dict:
    return update_capture(uow, owner_id, capture_id, {"status": "discarded"}, device_id=device_id)


def _ensure_pending(cap: Optional[Capture], capture_id: int) -> Capture:
    if cap is None:
        raise _not_found(CAPTURE)
    if cap.status != "pending":
        raise ConflictError(
            "该灵感已处理过（不可重复转出）",
            code="CAPTURE_ALREADY_FILED",
            details={"status": cap.status, "filed_as": cap.filed_as, "filed_ref": cap.filed_ref},
        )
    return cap


def file_capture_to_task(
    uow: UnitOfWork,
    owner_id: Optional[int],
    capture_id: int,
    body: Dict[str, Any],
    *,
    actor_id: Optional[int] = None,
    device_id: Optional[str] = None,
) -> dict:
    """转任务（§三.1）：建 task + 回填 capture，两条 change_log 同事务。

    幂等与并发：对已 `filed` 的行再转 → 409 `CAPTURE_ALREADY_FILED`。
    `filed_ref` 用服务端 task id（动作离线置灰，id 恒可用；跳转也按 id）。
    """
    cap = _ensure_pending(uow.captures.get(capture_id, owner_id), capture_id)
    title = str(body.get("title") or "").strip() or _first_line(cap.content) or "未命名灵感"
    raw: Dict[str, Any] = {
        "title": title,
        "detail": cap.content,
        "source": "capture",
        "source_ref": str(cap.id),
    }
    for key in ("project", "priority", "work_date", "tags"):
        if body.get(key) not in (None, "", []):
            raw[key] = body[key]
    task = task_service.create_from_raw(uow, owner_id, raw, actor_id=actor_id, device_id=device_id)
    _file_capture(uow, cap, "task", str(task["id"]), owner_id, device_id)
    return {"capture": serialize_capture(cap), "task": task}


def file_capture_to_material(
    uow: UnitOfWork,
    owner_id: Optional[int],
    capture_id: int,
    body: Dict[str, Any],
    *,
    device_id: Optional[str] = None,
) -> dict:
    """转资料（§三.1）：建 note 类 material + 回填 capture（同事务两条变更流）。"""
    cap = _ensure_pending(uow.captures.get(capture_id, owner_id), capture_id)
    material = create_material(
        uow,
        owner_id,
        {
            "kind": "note",
            "title": str(body.get("title") or "").strip() or _first_line(cap.content) or "未命名资料",
            "body": cap.content,
            "source": "capture",
            "tags": body.get("tags") or None,
        },
        device_id=device_id,
    )
    _file_capture(uow, cap, "material", str(material["id"]), owner_id, device_id)
    return {"capture": serialize_capture(cap), "material": material}


def _file_capture(
    uow: UnitOfWork,
    cap: Capture,
    filed_as: str,
    filed_ref: str,
    owner_id: Optional[int],
    device_id: Optional[str],
) -> None:
    changed = uow.captures.patch(
        cap, {"status": "filed", "filed_as": filed_as, "filed_ref": filed_ref}
    )
    uow.changes.record(
        CAPTURE,
        cap.id,
        "update",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=changed,
        version_after=cap.version,
        device_id=device_id,
    )


# ── materials ───────────────────────────────────────────────────────────
def list_materials(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    *,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    keyword: Optional[str] = None,
    cursor: Optional[int] = None,
    size: int = 50,
) -> tuple:
    rows, next_cursor, total = uow.materials.list_page(
        scope, status=status, kind=kind, keyword=keyword, cursor=cursor, size=size
    )
    return [serialize_material(r) for r in rows], next_cursor, total


def get_material(uow: UnitOfWork, scope: Optional[Sequence[int]], material_id: int) -> dict:
    return _read_one(uow, MATERIAL, uow.materials, scope, material_id)


def _validate_material(patch: dict, *, creating: bool, row: Optional[Material] = None) -> None:
    kind = patch.get("kind")
    if kind is not None:
        if creating and kind not in MATERIAL_KINDS:
            raise ValidationError(f"非法资料类型：{kind}", code="MATERIAL_KIND_INVALID")
        if not creating:
            raise ValidationError(
                "资料类型创建后不可修改（换类型 = 新建 + 归档旧行，D-22）",
                code="MATERIAL_KIND_IMMUTABLE",
            )
    status = patch.get("status")
    if status is not None and status not in MATERIAL_STATUSES:
        raise ValidationError(f"非法状态：{status}", code="MATERIAL_STATUS_INVALID")
    if "title" in patch:
        title = str(patch.get("title") or "").strip()
        if not title:
            raise ValidationError("资料标题不能为空", code="MATERIAL_TITLE_REQUIRED")
        patch["title"] = title
    if creating:
        kind_value = patch.get("kind") or "note"
        if kind_value == "link" and not str(patch.get("url") or "").strip():
            raise ValidationError("链接类资料必须提供 url", code="MATERIAL_URL_REQUIRED")
        if kind_value == "file" and (
            patch.get("file_root_id") is None or not str(patch.get("rel_path") or "").strip()
        ):
            raise ValidationError(
                "文件类资料必须提供 file_root_id 与 rel_path", code="MATERIAL_FILE_REF_REQUIRED"
            )


def create_material(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    data = dict(raw)
    data.setdefault("kind", "note")
    data["source"] = "capture" if data.get("source") == "capture" else "manual"
    return _create(
        uow,
        MATERIAL,
        uow.materials,
        owner_id,
        data,
        validate=_validate_material,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_material(
    uow: UnitOfWork,
    owner_id: Optional[int],
    material_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _update(
        uow,
        MATERIAL,
        uow.materials,
        owner_id,
        material_id,
        patch,
        validate=_validate_material,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_material(
    uow: UnitOfWork,
    owner_id: Optional[int],
    material_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    _delete(
        uow,
        MATERIAL,
        uow.materials,
        owner_id,
        material_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )


# ── events ──────────────────────────────────────────────────────────────
def list_events(
    uow: UnitOfWork,
    scope: Optional[Sequence[int]],
    *,
    day: Optional[date_type] = None,
    date_from: Optional[date_type] = None,
    date_to: Optional[date_type] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 200,
) -> tuple:
    """`date` = 本地日历日 → `[day_start_utc, day_end_utc)` 半开区间（§三.3）。"""
    start_utc: Optional[datetime] = None
    end_utc: Optional[datetime] = None
    if day is not None:
        start_utc, end_utc = clock.day_bounds_utc(day)
    elif date_from is not None or date_to is not None:
        first = date_from or date_to
        last = date_to or date_from
        start_utc, _ = clock.day_bounds_utc(first)
        _, end_utc = clock.day_bounds_utc(last)
    rows, total = uow.events.list_in_window(
        scope, start_utc=start_utc, end_utc=end_utc, status=status, keyword=keyword, size=limit
    )
    return [serialize_event(r) for r in rows], total


def get_event(uow: UnitOfWork, scope: Optional[Sequence[int]], event_id: int) -> dict:
    return _read_one(uow, EVENT, uow.events, scope, event_id)


def _validate_event(patch: dict, *, creating: bool, row: Optional[Event] = None) -> None:
    if "title" in patch:
        title = str(patch.get("title") or "").strip()
        if not title:
            raise ValidationError("日程标题不能为空", code="EVENT_TITLE_REQUIRED")
        patch["title"] = title
    status = patch.get("status")
    if status is not None and status not in EVENT_STATUSES:
        raise ValidationError(f"非法状态：{status}", code="EVENT_STATUS_INVALID")
    for key in ("start_at", "end_at"):
        if isinstance(patch.get(key), datetime):
            patch[key] = _utc_naive(patch[key])
    if creating and patch.get("start_at") is None:
        raise ValidationError("日程必须有开始时间", code="EVENT_START_REQUIRED")
    start, end = patch.get("start_at"), patch.get("end_at")
    if start is not None and end is not None and end < start:
        raise ValidationError("结束时间不能早于开始时间", code="EVENT_TIME_RANGE_INVALID")


def create_event(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _create(
        uow,
        EVENT,
        uow.events,
        owner_id,
        raw,
        validate=_validate_event,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_event(
    uow: UnitOfWork,
    owner_id: Optional[int],
    event_id: int,
    patch: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    return _update(
        uow,
        EVENT,
        uow.events,
        owner_id,
        event_id,
        patch,
        validate=_validate_event,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_event(
    uow: UnitOfWork,
    owner_id: Optional[int],
    event_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    _delete(
        uow,
        EVENT,
        uow.events,
        owner_id,
        event_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )


# ── 首屏三卡（§四）──────────────────────────────────────────────────────
def inbox_summary(uow: UnitOfWork, owner_id: Optional[int], top_n: int = 5) -> dict:
    """`inbox` 卡：pending 计数 + 最近 top_n。与 `GET /captures?status=pending` 同一套谓词。"""
    rows, _, total = uow.captures.list_page(_scope_of(owner_id), status="pending", size=top_n)
    return {
        "count": total,
        "items": [
            {
                "id": r.id,
                "kind": r.kind,
                "content_short": _first_line(r.content, 80),
                # 首屏载荷约定：时刻型字段带显式 Z（overview 时区口径）
                "created_at": f"{r.created_at.isoformat()}Z" if r.created_at else None,
            }
            for r in rows
        ],
    }


def schedule_summary(uow: UnitOfWork, owner_id: Optional[int], day: date_type, top_n: int = 5) -> dict:
    """`schedule` 卡：今日日程（跨天事件两头都在），与 `/events?date=` 同一谓词。"""
    start_utc, end_utc = clock.day_bounds_utc(day)
    rows, total = uow.events.list_in_window(
        _scope_of(owner_id), start_utc=start_utc, end_utc=end_utc, size=top_n
    )
    return {
        "count": total,
        "items": [
            {
                "id": r.id,
                "title": r.title,
                "start_at": f"{r.start_at.isoformat()}Z" if r.start_at else None,
                "end_at": f"{r.end_at.isoformat()}Z" if r.end_at else None,
                "all_day": bool(r.all_day),
            }
            for r in rows
        ],
    }


def _scope_of(owner_id: Optional[int]) -> Optional[List[int]]:
    """首屏卡的归属口径：带 owner 时限定本人；None（单机无归属）不过滤。"""
    return [int(owner_id)] if owner_id is not None else None