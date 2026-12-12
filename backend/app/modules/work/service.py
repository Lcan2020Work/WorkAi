"""任务用例服务：事务边界与业务规则在这里，路由层只做 HTTP。

写操作一律在同一事务内追加 change_log（UoW 提交），保证「实体 + 变更流」不错位。
读取一律经 `scope_owner_ids()` 注入的数据范围（M4a 第 3 步）：None=全员（all），
列表=限定集合；范围外单条直访 → 403 + denied 审计（权限矩阵 §2.3），不用 404 掩盖越权。
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core import clock
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.policies import deny
from app.db.models import (
    API_SUBTASK_ORDER_BASE,
    OUTCOME_KINDS,
    TASK_PRIORITIES,
    TASK_STATUSES,
    Subtask,
    Task,
    TimeEntry,
    User,
)
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.work.schemas import TaskOut
from app.services import search_service

logger = logging.getLogger("workai.task")

DATE_FIELDS = ("work_date", "due_date")


def _coerce(patch: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(patch)
    for key in DATE_FIELDS:
        value = out.get(key)
        if isinstance(value, datetime):
            out[key] = value.date()
    return out


def serialize(task: Task) -> dict:
    """实体 → 响应 dict（含 tags / subtasks / 项目名）。

    TD-30 单一出口（M2-D）：输出统一过 `TaskOut` 校验——字段清单只此一份，
    少字段会在这里直接报错（“建不起来”），而不是被 response_model 静默过滤。
    `mode="json"` 把 date/datetime 转 ISO 串，与旧实现逐字节等价。
    """
    raw = {
        "id": task.id,
        "owner_id": task.owner_id,
        "title": task.title,
        "detail": task.detail,
        "status": task.status,
        "priority": task.priority,
        "work_date": task.work_date,
        "due_date": task.due_date,
        "project_id": task.project_id,
        "project": task.project.name if task.project else None,
        "link": task.link,
        "external_ref": task.external_ref,
        "source": task.source,
        "plan_min": task.plan_min,
        "spent_min": task.spent_min,
        "is_key": task.is_key,
        "sort_order": task.sort_order,
        "outcome_flags": task.outcome_flags,
        "tags": task.tags or [],
        "subtasks": [
            {"id": s.id, "title": s.title, "done": s.done, "sort_order": s.sort_order} for s in task.subtasks
        ],
        "started_at": task.started_at,
        "ended_at": task.ended_at,
        "completed_at": task.completed_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "version": task.version,
    }
    return TaskOut.model_validate(raw).model_dump(mode="json")


def list_tasks(
    uow: UnitOfWork, scope: Optional[List[int]], **filters: Any
) -> Tuple[List[dict], Optional[int], int]:
    """`scope` = `scope_owner_ids(user)` 的返回值：None=全员（all），list=限定集合。"""
    items, next_cursor, total = uow.tasks.list_page_scoped(scope, **filters)
    return [serialize(t) for t in items], next_cursor, total


def get_task(
    uow: UnitOfWork,
    scope: Optional[List[int]],
    task_id: int,
    *,
    actor: Optional[User] = None,
) -> dict:
    """按数据范围读单条：不存在=404；存在但不在范围内=403 + denied（§2.3）。"""
    task = uow.tasks.get_any(task_id)
    if task is None:
        raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")
    if scope is not None and task.owner_id not in scope:
        deny(
            actor,
            "task:read",
            target_type="task",
            target_id=task_id,
            message="无权读取该任务",
            detail="任务所有人不在数据范围内",
        )
    return serialize(task)


def create_task(
    uow: UnitOfWork,
    owner_id: Optional[int],
    payload: dict,
    *,
    tags: Optional[List[str]] = None,
    client_uuid: Optional[str] = None,
    actor_id: Optional[int] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValidationError("标题不能为空", code="TASK_TITLE_REQUIRED")
    _validate_outcome_flags(payload.get("outcome_flags"))

    # 幂等：同一 client_op_id 重放（离线队列补同步）不再产生第二条
    if client_op_id and uow.changes.exists_op(client_op_id):
        existing = uow.tasks.get_by_client_uuid(client_uuid or "", owner_id)
        if existing is not None:
            logger.info("幂等命中，跳过重复创建 client_op_id=%s", client_op_id)
            return serialize(existing)

    task = uow.tasks.create(owner_id, {**_coerce(payload), "title": title, "client_uuid": client_uuid})
    if tags:
        uow.tasks.sync_tags(task, tags)

    uow.changes.record(
        "task",
        task.id,
        "create",
        owner_id=owner_id,
        actor_id=actor_id if actor_id is not None else owner_id,
        patch=serialize(task),
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    search_service.index_row(uow, "task", task)
    return serialize(task)


def update_task(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    patch: dict,
    *,
    tags: Optional[List[str]] = None,
    base_version: Optional[int] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = uow.tasks.get(task_id, owner_id)
    if task is None:
        raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")

    if client_op_id and uow.changes.exists_op(client_op_id):
        logger.info("幂等命中，跳过重复更新 client_op_id=%s", client_op_id)
        return serialize(task)

    # 乐观锁：冲突不丢弃，落 sync_conflicts 供人工处理（修复 D1）
    if base_version is not None and base_version != task.version:
        _record_conflict(uow, owner_id, task, patch, base_version, client_op_id, device_id)
        raise ConflictError(
            "任务已被其它端修改，请刷新后重试",
            code="TASK_VERSION_CONFLICT",
            details={
                "task_id": task_id,
                "server_version": task.version,
                "base_version": base_version,
                "server": serialize(task),
            },
        )

    _validate_enum(patch)
    _validate_outcome_flags(patch.get("outcome_flags"))
    changed = uow.tasks.patch(task, _coerce(patch))
    if tags is not None:
        uow.tasks.sync_tags(task, tags)
        changed = {**changed, "tags": tags}
    if changed:
        uow.changes.record(
            "task",
            task.id,
            "update",
            owner_id=owner_id,
            actor_id=owner_id,
            patch=changed,
            version_after=task.version,
            device_id=device_id,
            client_op_id=client_op_id,
        )
    search_service.index_row(uow, "task", task)
    return serialize(task)


def create_from_raw(
    uow: UnitOfWork,
    owner_id: Optional[int],
    raw: Dict[str, Any],
    *,
    actor_id: Optional[int] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    """路由与 /sync/push 共用的创建入口：一次处理 tags / 项目名 / client_uuid。

    保留两份同样的拆字段逻辑早晚会长歪（M0-C 把它收进服务层）。
    `actor_id` 与 `owner_id` 分离（M-07）：leader 代建时 owner=组员、actor=leader。
    """
    data = dict(raw)
    tags = data.pop("tags", None)
    client_uuid = data.pop("client_uuid", None)
    project_name = data.pop("project", None)
    if project_name and not data.get("project_id"):
        project = uow.projects.get_or_create_by_name(project_name, owner_id)
        data["project_id"] = project.id if project else None
    return create_task(
        uow,
        owner_id,
        data,
        tags=tags,
        client_uuid=client_uuid,
        actor_id=actor_id,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def update_from_raw(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    raw: Dict[str, Any],
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    patch = dict(raw)
    tags = patch.pop("tags", None)
    base_version = patch.pop("base_version", None)
    return update_task(
        uow,
        owner_id,
        task_id,
        patch,
        tags=tags,
        base_version=base_version,
        client_op_id=client_op_id,
        device_id=device_id,
    )


def delete_task(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> None:
    task = uow.tasks.get(task_id, owner_id)
    if task is None:
        raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")
    if client_op_id and uow.changes.exists_op(client_op_id):
        return
    uow.tasks.soft_delete(task)  # 软删除：可撤销、同步墓碑
    uow.changes.record(
        "task",
        task.id,
        "delete",
        owner_id=owner_id,
        actor_id=owner_id,
        # 墓碑只带摘要，正文不随变更流扩散到其它设备
        patch={"title": task.title, "summary_only": True},
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    search_service.drop_row(uow, "task", task.id)


def restore_task(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = uow.tasks.get(task_id, owner_id)
    if task is None:
        # 已软删的记录不在可见范围内，单独取
        task = uow.session.query(Task).filter(Task.id == task_id, Task.owner_id == owner_id).first()
        if task is None or task.deleted_at is None:
            raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")
    uow.tasks.restore(task)
    uow.changes.record(
        "task",
        task.id,
        "restore",
        owner_id=owner_id,
        actor_id=owner_id,
        patch={"title": task.title},
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    search_service.index_row(uow, "task", task)
    return serialize(task)


def add_focus(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    minutes: float,
    *,
    kind: str = "focus",
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    if minutes <= 0 or minutes > 1440:
        raise ValidationError("专注时长需在 1~1440 分钟之间", code="FOCUS_MINUTES_INVALID")
    task = uow.tasks.get(task_id, owner_id)
    if task is None:
        raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")
    # 幂等：同键重放不得再写第二个 change_log（client_op_id 有唯一约束，重写会
    # 直接撞成 500）——与 start_timer/stop_timer 同口径，且必须在写明细之前判。
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)

    uow.tasks.add_focus(task, minutes)
    uow.session.add(
        TimeEntry(
            task_id=task.id,
            kind=kind,
            minutes=minutes,
            # 与 stop_timer 同口径：走 clock 唯一入口（TD-26），日界/时区由它裁定
            day=clock.local_today(),
            owner_id=owner_id,
        )
    )
    uow.changes.record(
        "task",
        task.id,
        "update",
        owner_id=owner_id,
        actor_id=owner_id,
        patch={"spent_min": task.spent_min},
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    return serialize(task)


# ---------------- 计时 / 子任务（B5，工作中心 §四.11）----------------
# 公共语义：不收 base_version（时间型/聚合内操作后写者胜，version bump 让并发
# PATCH 正常吃 409）；子任务变更记聚合 patch={"subtasks":[...]}，与桥同款形状。


def _utc_naive(moment: datetime) -> datetime:
    """客户端带来的 at 可能是 aware ISO（带 Z）：库内约定 naive UTC（ADR-011）。"""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _get_task(uow: UnitOfWork, owner_id: Optional[int], task_id: int) -> Task:
    task = uow.tasks.get(task_id, owner_id)
    if task is None:
        raise NotFoundError("任务不存在", code="TASK_NOT_FOUND")
    return task


def _record_subtasks(
    uow: UnitOfWork,
    task: Task,
    owner_id: Optional[int],
    client_op_id: Optional[str],
    device_id: Optional[str],
) -> None:
    uow.changes.record(
        "task",
        task.id,
        "update",
        owner_id=owner_id,
        actor_id=owner_id,
        patch={
            "subtasks": [
                {"title": s.title, "done": s.done, "sort_order": s.sort_order} for s in task.subtasks
            ]
        },
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )


def start_timer(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    *,
    at: Optional[datetime] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = _get_task(uow, owner_id, task_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)
    # 计时中 → 幂等 no-op：不重置起始、不 bump version，防离线重放乱序覆盖起始时间
    if task.started_at is not None and task.ended_at is None:
        return serialize(task)
    moment = _utc_naive(at) if at is not None else now_utc()
    changed = uow.tasks.patch(task, {"started_at": moment, "ended_at": None})
    uow.changes.record(
        "task",
        task.id,
        "update",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=changed,
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    return serialize(task)


def stop_timer(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    *,
    at: Optional[datetime] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = _get_task(uow, owner_id, task_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)
    if task.started_at is None or task.ended_at is not None:
        raise ValidationError("任务未在计时中", code="TASK_TIMER_NOT_RUNNING")
    moment = _utc_naive(at) if at is not None else now_utc()
    # 与 legacy TD-29 同式：负值（客户端时钟回拨）兜底 1 分钟，不吞掉这次计时
    minutes = max(1, round((moment - task.started_at).total_seconds() / 60))
    started = task.started_at
    changed = uow.tasks.patch(task, {"ended_at": moment, "spent_min": int((task.spent_min or 0) + minutes)})
    # started_at 保留（与桥 sticky 同构）：running = started_at && !ended_at
    uow.session.add(
        TimeEntry(
            task_id=task.id,
            kind="timer",
            minutes=minutes,
            day=clock.local_today(),
            started_at=started,
            ended_at=moment,
            owner_id=owner_id,
        )
    )
    uow.changes.record(
        "task",
        task.id,
        "update",
        owner_id=owner_id,
        actor_id=owner_id,
        patch=changed,
        version_after=task.version,
        device_id=device_id,
        client_op_id=client_op_id,
    )
    return serialize(task)


def add_subtask(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    title: str,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = _get_task(uow, owner_id, task_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)
    clean = str(title or "").strip()[:300]
    if not clean:
        raise ValidationError("子任务标题不能为空", code="SUBTASK_TITLE_REQUIRED")
    # 键空间隔离（TD-32）：新 API 行从 API_SUBTASK_ORDER_BASE 起递增，
    # 桥的全量对账（sort_order=legacy id 作键）碰不到它们
    next_order = (
        max(
            (s.sort_order for s in task.subtasks if s.sort_order >= API_SUBTASK_ORDER_BASE),
            default=API_SUBTASK_ORDER_BASE,
        )
        + 1
    )
    task.subtasks.append(Subtask(title=clean, sort_order=next_order, owner_id=owner_id))
    task.version += 1
    uow.session.flush()
    _record_subtasks(uow, task, owner_id, client_op_id, device_id)
    return serialize(task)


def _get_subtask(task: Task, subtask_id: int) -> Subtask:
    for sub in task.subtasks:
        if sub.id == subtask_id:
            return sub
    raise NotFoundError("子任务不存在", code="SUBTASK_NOT_FOUND")


def update_subtask(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    subtask_id: int,
    *,
    title: Optional[str] = None,
    done: Optional[bool] = None,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = _get_task(uow, owner_id, task_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)
    sub = _get_subtask(task, subtask_id)
    changed = False
    if title is not None:
        clean = str(title).strip()[:300]
        if not clean:
            raise ValidationError("子任务标题不能为空", code="SUBTASK_TITLE_REQUIRED")
        if clean != sub.title:
            sub.title = clean
            changed = True
    if done is not None and bool(done) != bool(sub.done):
        sub.done = bool(done)
        sub.completed_at = now_utc() if sub.done else None
        changed = True
    if changed:
        task.version += 1
        uow.session.flush()
        _record_subtasks(uow, task, owner_id, client_op_id, device_id)
    return serialize(task)


def delete_subtask(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task_id: int,
    subtask_id: int,
    *,
    client_op_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> dict:
    task = _get_task(uow, owner_id, task_id)
    if client_op_id and uow.changes.exists_op(client_op_id):
        return serialize(task)
    sub = _get_subtask(task, subtask_id)
    task.subtasks.remove(sub)  # 硬删（legacy 子任务同语义，无软删列）
    task.version += 1
    uow.session.flush()
    _record_subtasks(uow, task, owner_id, client_op_id, device_id)
    return serialize(task)


def _validate_outcome_flags(flags: Any) -> None:
    """`outcome_flags` 只能是 `{OUTCOME_KINDS 里的键: 真假值}`（§六 `TASK_OUTCOME_KIND_INVALID`）。

    为什么要在校验层拦而不是随它存进去：首屏成果卡是
    `json_extract(outcome_flags, '$.<kind>') = 1` 投影出来的，键名打错一个字母
    （`repotr`）、值写成 `"yes"` —— 都**不会报错，只会永远不计数**。用户点了「标记成
    果」而卡片不动，等于静默吞掉一次操作，比直接报错难查得多。

    值接受 `bool` / `int` / `None`：SQLite 下 `true` 与 `1` 同形，`false`/`null` 就是
    「取消标记」，都是合法意图。**不另发明一个错误码**：非法值与非法键对调用方是同一
    件事（「这个 patch 的 outcome_flags 不是合法的 {kind: bool} 映射」），靠 `details`
    里的 `bad_keys` / `bad_values` 区分即可。
    """
    if flags is None:
        return
    if not isinstance(flags, dict):
        raise ValidationError(
            "outcome_flags 必须是 {成果类型: true/false} 对象",
            code="TASK_OUTCOME_KIND_INVALID",
            details={"allowed_kinds": list(OUTCOME_KINDS)},
        )
    bad_keys = sorted(set(flags) - set(OUTCOME_KINDS))
    bad_values = sorted(
        str(key)
        for key, value in flags.items()
        if key in OUTCOME_KINDS and not isinstance(value, (bool, int, type(None)))
    )
    # `isinstance(True, int)` 为真，所以 bool 不必单独列；但要挡掉 float/str/dict
    if bad_keys or bad_values:
        raise ValidationError(
            "outcome_flags 含非法项："
            + "、".join(
                filter(
                    None,
                    [
                        f"未知类型 {bad_keys}" if bad_keys else "",
                        f"非法取值 {bad_values}" if bad_values else "",
                    ],
                )
            ),
            code="TASK_OUTCOME_KIND_INVALID",
            details={
                "allowed_kinds": list(OUTCOME_KINDS),
                "bad_keys": bad_keys,
                "bad_values": bad_values,
            },
        )


def _validate_enum(patch: dict) -> None:
    status = patch.get("status")
    if status is not None and status not in TASK_STATUSES:
        raise ValidationError(f"非法状态：{status}", code="TASK_STATUS_INVALID")
    priority = patch.get("priority")
    if priority is not None and priority not in TASK_PRIORITIES:
        raise ValidationError(f"非法优先级：{priority}", code="TASK_PRIORITY_INVALID")


def _record_conflict(
    uow: UnitOfWork,
    owner_id: Optional[int],
    task: Task,
    patch: dict,
    base_version: Optional[int],
    client_op_id: Optional[str],
    device_id: Optional[str],
) -> None:
    # 必须走独立事务：紧接着要抛 ConflictError，外层 UoW 会回滚，
    # 若写在同一会话里冲突记录就跟着没了（又变成静默丢数据）。
    uow.conflicts.record_durable(
        entity_type="task",
        entity_id=str(task.id),
        owner_id=owner_id,
        device_id=device_id,
        client_op_id=client_op_id,
        reason="version_mismatch",
        base_version=base_version,
        local_patch=patch,
        server_snapshot=serialize(task),
    )
