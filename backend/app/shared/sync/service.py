"""同步用例。

pull：增量变更流 + 冲突可见性。
push：把客户端 outbox 的批量操作逐条应用（**逐条独立事务**，幂等可重发）。

M2-A 起 `_apply_one` 按 `entity` 分发（task / capture / material / event / project）；
M3-A 扩 review / experience（知识库与度量 §八：轻量日记类进协议；documents 在线写不进，D-24）。
未知实体仍明确回 `SYNC_ENTITY_UNSUPPORTED`，不假装成功。
跨实体领域动作（capture 转任务/转资料）**不进协议**（D-19）——它们创建的是另一张表的行，
离线模拟会与 outbox 合并语义冲突，前端离线置灰。
"""

import logging
from typing import Callable, Dict, List, Optional

from pydantic import ValidationError as PydanticValidationError

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError, ValidationError
from app.db.models import SyncConflict
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.growth import service as growth_service
from app.modules.growth.schemas import (
    ExperienceCreate,
    ExperiencePatch,
    ReviewCreate,
    ReviewPatch,
)
from app.modules.info import service as info_service
from app.modules.info.schemas import (
    CaptureCreate,
    CapturePatch,
    EventCreate,
    EventPatch,
    MaterialCreate,
    MaterialPatch,
)
from app.modules.work import project_service
from app.modules.work import service as task_service
from app.modules.work.schemas import SubtaskCreate, SubtaskPatch, TaskCreate, TaskPatch, TimerMark
from app.schemas.project import ProjectCreate, ProjectPatch
from app.shared.sync.compaction import read_min_cursor
from app.shared.sync.device_repo import serialize_device
from app.shared.sync.schemas import PushOp

logger = logging.getLogger("workai.sync")


def pull_changes(
    uow: UnitOfWork,
    since: int = 0,
    limit: Optional[int] = None,
    entity_types: Optional[List[str]] = None,
    owner_id: Optional[int] = None,
) -> dict:
    settings = get_settings()
    size = min(max(1, limit or settings.sync_batch_limit), 2000)
    changes = uow.changes.changes_since(max(0, since), size, entity_types, owner_id)
    return {
        "changes": changes,
        "next_cursor": changes[-1]["cursor"] if changes else since,
        "has_more": len(changes) == size,
        # M5-E：随每页带回压缩水位，客户端落盘时即可判定自己是否已经跳窗
        "min_cursor": read_min_cursor(uow.session),
        "server_time": now_utc().isoformat(),
    }


def conflict_summary(uow: UnitOfWork, owner_id: Optional[int] = None) -> dict:
    open_count = uow.conflicts.count_open(owner_id)
    recent = uow.conflicts.open_items(owner_id, limit=20)
    return {
        "open": open_count,
        "items": [
            {
                "id": c.id,
                "entity_type": c.entity_type,
                "entity_id": c.entity_id,
                "reason": c.reason,
                "base_version": c.base_version,
                "device_id": c.device_id,
                # B6 / TD-15：客户端对账 outbox 冲突条目 → 服务端 sync_conflicts 行的唯一精确匹配键
                "client_op_id": c.client_op_id,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in recent
        ],
    }


def conflict_detail(uow: UnitOfWork, conflict_id: int, owner_id: Optional[int] = None) -> dict:
    """单条冲突的两端内容 —— 字段级 diff 的唯一数据源（B6 / §四.12 D-12）。

    `local_patch` / `server_snapshot` 自 M0-C 起就在落库，但此前**只写不读**（幻影数据）；
    本函数是第一个读出口。摘要端点仍只回摘要字段：20 条 × 全量快照会把列表撑爆。
    """
    conflict = _require_conflict(uow, conflict_id, owner_id)
    return {
        "id": conflict.id,
        "entity_type": conflict.entity_type,
        "entity_id": conflict.entity_id,
        "reason": conflict.reason,
        "base_version": conflict.base_version,
        "device_id": conflict.device_id,
        "client_op_id": conflict.client_op_id,
        "created_at": conflict.created_at.isoformat() if conflict.created_at else None,
        "resolution": conflict.resolution,
        "resolved_at": conflict.resolved_at.isoformat() if conflict.resolved_at else None,
        "local_patch": conflict.local_patch,
        "server_snapshot": conflict.server_snapshot,
    }


def resolve_conflict(
    uow: UnitOfWork, conflict_id: int, resolution: str, owner_id: Optional[int] = None
) -> dict:
    """冲突销账：只写 `resolution` / `resolved_at`，**不动实体**（§四.12 红线）。

    实体落定由客户端配套的 push 完成，顺序必须是「merged payload push 到 applied」→ 再
    resolve；反过来会得到「账已销、服务端还是旧值」的假销账。
    已 resolved 的行允许重写：客户端可能在 applied 与 resolve 之间崩溃，重放必须能收敛，
    因此这里按幂等处理而不是报错（历史行走 `conflict_detail` 仍可取回）。
    """
    conflict = _require_conflict(uow, conflict_id, owner_id)
    return uow.conflicts.resolve(conflict, resolution)


def _require_conflict(uow: UnitOfWork, conflict_id: int, owner_id: Optional[int]) -> SyncConflict:
    conflict = uow.conflicts.get(conflict_id, owner_id)
    if conflict is None:
        raise NotFoundError(
            f"冲突记录 {conflict_id} 不存在或不属于当前用户",
            code="SYNC_CONFLICT_NOT_FOUND",
        )
    return conflict


def sync_state(
    uow: UnitOfWork,
    owner_id: Optional[int] = None,
    *,
    device_key: Optional[str] = None,
    user_agent: Optional[str] = None,
    pushed: bool = False,
) -> dict:
    """客户端开工前先问一句：服务端到哪了、有没有等我处理的冲突。

    M5-E：带 X-Device-Id 时顺带为该设备 upsert sync_devices（TD-21），响应回本设备信息；
    同时带上 change_log 压缩水位 min_cursor（跳窗判定，PROD §5.5）。
    """
    server_cursor = uow.changes.max_cursor(owner_id)
    device = None
    if device_key:
        row = uow.devices.touch(
            device_key,
            user_id=owner_id,
            user_agent=user_agent,
            cursor=server_cursor,
            pushed=pushed,
        )
        device = serialize_device(row)
    return {
        "server_cursor": server_cursor,
        "min_cursor": read_min_cursor(uow.session),
        "open_conflicts": uow.conflicts.count_open(owner_id),
        "server_time": now_utc().isoformat(),
        "device": device,
    }


def push_ops(
    ops: List[PushOp],
    owner_id: Optional[int],
    device_id: Optional[str] = None,
    *,
    user_agent: Optional[str] = None,
) -> dict:
    """逐条应用离线操作。

    为什么不用一个大事务：一条坏数据会让整批回退，客户端重放就进入死循环；
    而幂等键已经保证「重发不会重复生效」，所以逐条提交更安全。
    """
    results: List[dict] = []
    tally = {"applied": 0, "duplicate": 0, "conflict": 0, "failed": 0}
    for op in ops:
        outcome = _apply_one(op, owner_id, device_id)
        tally[outcome["status"]] = tally.get(outcome["status"], 0) + 1
        results.append(outcome)

    # 名称与 schema 对齐（duplicates/failures 是复数，applied/conflict 单数会写错）
    with UnitOfWork() as uow:
        state = sync_state(uow, owner_id, device_key=device_id, user_agent=user_agent, pushed=True)
    return {
        "results": results,
        "applied": tally["applied"],
        "duplicates": tally["duplicate"],
        "conflicts": tally["conflict"],
        "failures": tally["failed"],
        **state,
    }


def _apply_one(op: PushOp, owner_id: Optional[int], device_id: Optional[str]) -> dict:
    base = {"client_op_id": op.client_op_id, "entity": op.entity, "op": op.op, "ref_uuid": op.ref_uuid}
    handler = _HANDLERS.get(op.entity)
    if handler is None:
        # 新实体接入前先明说，不假装成功
        return {
            **base,
            "status": "failed",
            "error": {"code": "SYNC_ENTITY_UNSUPPORTED", "message": f"实体 {op.entity} 尚未接入同步"},
        }
    try:
        with UnitOfWork() as uow:
            if uow.changes.exists_op(op.client_op_id):
                return {**base, "status": "duplicate", **_locate(uow, op, owner_id)}
            return {**base, "status": "applied", **handler(uow, op, owner_id, device_id)}
    except ConflictError as exc:
        details = exc.details or {}
        # 冲突记录已在独立事务落库（各域 service._record_conflict），这里只回给客户端决策所需信息
        return {
            **base,
            "status": "conflict",
            "entity_id": (
                details.get("entity_id") or details.get("task_id") or details.get("project_id") or op.entity_id
            ),
            "server_version": details.get("server_version"),
            "error": {"code": exc.code, "message": exc.message},
        }
    except AppError as exc:
        return {
            **base,
            "status": "failed",
            "entity_id": op.entity_id,
            "error": {"code": exc.code, "message": exc.message},
        }
    except PydanticValidationError as exc:
        errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "")} for e in exc.errors()[:3]]
        return {
            **base,
            "status": "failed",
            "entity_id": op.entity_id,
            "error": {"code": "SYNC_OP_INVALID", "message": "操作内容校验失败"},
            "details": {"errors": errors},
        }
    except Exception:  # noqa: BLE001 —— 不因一条异常打断整批，也不向客户端泄漏堆栈
        logger.exception("同步操作处理失败 client_op_id=%s op=%s", op.client_op_id, op.op)
        return {
            **base,
            "status": "failed",
            "entity_id": op.entity_id,
            "error": {"code": "SYNC_OP_INTERNAL", "message": "服务端处理失败，请稍后重试"},
        }


def _dispatch_task(uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]) -> dict:
    """任务域：CRUD + restore/focus + B5 计时与子任务五 op。"""
    payload = dict(op.payload or {})

    if op.op == "create":
        # 离线新建的本地引用写进 client_uuid，服务端回映射手动删除以外的引用关系（修 D2）
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = TaskCreate(**payload).model_dump(exclude_unset=True)
        task = task_service.create_from_raw(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": task["id"], "version": task["version"]}

    if op.op == "update":
        task_id = _require_target(op)
        patch = TaskPatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        task = task_service.update_from_raw(
            uow, owner_id, task_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": task["id"], "version": task["version"]}

    if op.op == "delete":
        task_id = _require_target(op)
        task_service.delete_task(uow, owner_id, task_id, client_op_id=op.client_op_id, device_id=device_id)
        return {"entity_id": task_id}

    if op.op == "restore":
        task_id = _require_target(op)
        task = task_service.restore_task(
            uow, owner_id, task_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": task["id"], "version": task["version"]}

    if op.op == "focus":
        task_id = _require_target(op)
        minutes = op.minutes if op.minutes is not None else payload.get("minutes")
        kind = op.kind or payload.get("kind") or "focus"
        if not minutes:
            raise ValidationError("focus 需要 minutes", code="FOCUS_MINUTES_INVALID")
        task = task_service.add_focus(
            uow,
            owner_id,
            task_id,
            float(minutes),
            kind=kind,
            client_op_id=op.client_op_id,
            device_id=device_id,
        )
        return {"entity_id": task["id"], "version": task["version"]}

    # ---------------- B5 五新 op（D-9，工作中心 §四.11）----------------
    # 计时 payload.at 由客户端入队时捕获：重放用服务器时间会让离线计时系统性错。
    if op.op in ("timer_start", "timer_stop"):
        task_id = _require_target(op)
        mark = TimerMark(**payload)
        apply = task_service.start_timer if op.op == "timer_start" else task_service.stop_timer
        task = apply(
            uow,
            owner_id,
            task_id,
            at=mark.at,
            client_op_id=op.client_op_id,
            device_id=device_id,
        )
        return {"entity_id": task["id"], "version": task["version"]}

    if op.op == "subtask_add":
        task_id = _require_target(op)
        body = SubtaskCreate(**payload)
        task = task_service.add_subtask(
            uow,
            owner_id,
            task_id,
            body.title,
            client_op_id=op.client_op_id,
            device_id=device_id,
        )
        # 新行 sort_order 最大（API 键空间在桥键之上），回带 id 供客户端回填
        newest = max(task["subtasks"], key=lambda s: s["sort_order"], default=None)
        return {
            "entity_id": task["id"],
            "version": task["version"],
            "details": {"subtask_id": newest["id"]} if newest else None,
        }

    if op.op in ("subtask_update", "subtask_delete"):
        task_id = _require_target(op)
        subtask_id = payload.pop("subtask_id", None)
        if not subtask_id:
            raise ValidationError(f"{op.op} 缺少 subtask_id", code="SYNC_OP_TARGET_MISSING")
        if op.op == "subtask_update":
            body = SubtaskPatch(**payload)
            task = task_service.update_subtask(
                uow,
                owner_id,
                task_id,
                int(subtask_id),
                title=body.title,
                done=body.done,
                client_op_id=op.client_op_id,
                device_id=device_id,
            )
        else:
            task = task_service.delete_subtask(
                uow,
                owner_id,
                task_id,
                int(subtask_id),
                client_op_id=op.client_op_id,
                device_id=device_id,
            )
        return {"entity_id": task["id"], "version": task["version"]}

    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_capture(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """收件箱：create / update / delete。转任务/转资料是跨表动作，不在协议内（D-19）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = CaptureCreate(**payload).model_dump(exclude_unset=True)
        capture = info_service.create_capture(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": capture["id"], "version": capture["version"]}
    if op.op == "update":
        capture_id = _require_target(op)
        patch = CapturePatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        capture = info_service.update_capture(
            uow, owner_id, capture_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": capture["id"], "version": capture["version"]}
    if op.op == "delete":
        capture_id = _require_target(op)
        info_service.delete_capture(
            uow, owner_id, capture_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": capture_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_material(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """资料库：create / update / delete。`kind` 创建后不可改（D-22，服务层拦）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = MaterialCreate(**payload).model_dump(exclude_unset=True)
        material = info_service.create_material(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": material["id"], "version": material["version"]}
    if op.op == "update":
        material_id = _require_target(op)
        patch = MaterialPatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        material = info_service.update_material(
            uow, owner_id, material_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": material["id"], "version": material["version"]}
    if op.op == "delete":
        material_id = _require_target(op)
        info_service.delete_material(
            uow, owner_id, material_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": material_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_event(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """日程：create / update / delete。时刻由服务层归一为 naive UTC（ADR-011）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = EventCreate(**payload).model_dump(exclude_unset=True)
        event = info_service.create_event(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": event["id"], "version": event["version"]}
    if op.op == "update":
        event_id = _require_target(op)
        patch = EventPatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        event = info_service.update_event(
            uow, owner_id, event_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": event["id"], "version": event["version"]}
    if op.op == "delete":
        event_id = _require_target(op)
        info_service.delete_event(
            uow, owner_id, event_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": event_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_project(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """项目：create / update / delete（M2-A 解锁写，重名 409 由服务层判）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = ProjectCreate(**payload).model_dump(exclude_unset=True)
        project = project_service.create_project(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": project["id"], "version": project["version"]}
    if op.op == "update":
        project_id = _require_target(op)
        patch = ProjectPatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        project = project_service.update_project(
            uow, owner_id, project_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": project["id"], "version": project["version"]}
    if op.op == "delete":
        project_id = _require_target(op)
        project_service.delete_project(
            uow, owner_id, project_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": project_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_review(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """复盘（知识库与度量 §八）：create / update / delete；kind 创建后不可改（服务层拦）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = ReviewCreate(**payload).model_dump(exclude_unset=True)
        review = growth_service.create_review(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": review["id"], "version": review["version"]}
    if op.op == "update":
        review_id = _require_target(op)
        patch = ReviewPatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        review = growth_service.update_review(
            uow, owner_id, review_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": review["id"], "version": review["version"]}
    if op.op == "delete":
        review_id = _require_target(op)
        growth_service.delete_review(
            uow, owner_id, review_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": review_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


def _dispatch_experience(
    uow: UnitOfWork, op: PushOp, owner_id: Optional[int], device_id: Optional[str]
) -> dict:
    """经验素材（§八）：create / update / delete；kind 创建后不可改（D-22 同口径）。"""
    payload = dict(op.payload or {})
    if op.op == "create":
        payload.setdefault("client_uuid", op.client_uuid or op.ref_uuid)
        raw = ExperienceCreate(**payload).model_dump(exclude_unset=True)
        item = growth_service.create_experience(
            uow, owner_id, raw, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": item["id"], "version": item["version"]}
    if op.op == "update":
        item_id = _require_target(op)
        patch = ExperiencePatch(**payload).model_dump(exclude_unset=True)
        if op.base_version is not None:
            patch["base_version"] = op.base_version
        item = growth_service.update_experience(
            uow, owner_id, item_id, patch, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": item["id"], "version": item["version"]}
    if op.op == "delete":
        item_id = _require_target(op)
        growth_service.delete_experience(
            uow, owner_id, item_id, client_op_id=op.client_op_id, device_id=device_id
        )
        return {"entity_id": item_id}
    raise ValidationError(f"不支持的操作：{op.op}", code="SYNC_OP_UNSUPPORTED")


_HANDLERS: Dict[str, Callable[[UnitOfWork, PushOp, Optional[int], Optional[str]], dict]] = {
    "task": _dispatch_task,
    "capture": _dispatch_capture,
    "material": _dispatch_material,
    "event": _dispatch_event,
    "project": _dispatch_project,
    "review": _dispatch_review,
    "experience": _dispatch_experience,
}


def _require_target(op: PushOp) -> int:
    if not op.entity_id:
        raise ValidationError(f"{op.op} 缺少 entity_id", code="SYNC_OP_TARGET_MISSING")
    return int(op.entity_id)


def _locate(uow: UnitOfWork, op: PushOp, owner_id: Optional[int]) -> dict:
    """幂等命中时尽量把客户端需要的 id / version 还给它的（重放安全但不让客户端盲）。

    五个已接入实体的仓储都提供 `get` / `get_by_client_uuid`，按 entity 选表查询。
    """
    attr = _LOCATE_REPOS.get(op.entity)
    repo = getattr(uow, attr) if attr else None
    if repo is None:
        return {"entity_id": op.entity_id, "version": None}
    if op.entity_id:
        row = repo.get(op.entity_id, owner_id)
        return {"entity_id": op.entity_id, "version": row.version if row else None}
    uuid = op.client_uuid or op.ref_uuid
    if uuid:
        row = repo.get_by_client_uuid(uuid, owner_id)
        if row is not None:
            return {"entity_id": row.id, "version": row.version}
    return {"entity_id": None, "version": None}


_LOCATE_REPOS: Dict[str, str] = {
    "task": "tasks",
    "capture": "captures",
    "material": "materials",
    "event": "events",
    "project": "projects",
    "review": "reviews",
    "experience": "experience",
}
