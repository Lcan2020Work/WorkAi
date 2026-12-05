"""旧 `/logs` 写路径 → `tasks` + `change_log` 的双写桥（需求 13 收口）。

**为什么必须有它**：0002 迁移只搬走了当时那批 `log_entries`，此后 UI 的主写入
（新建/编辑/计时/专注/子任务/模板/AI/自动化动作）仍然只落 `log_entries`，
`tasks` 与 `change_log` 不再增长——于是「总览和 AI 看到的世界」与「同步协议看到的
世界」从那一刻起分叉，跨设备/线上根本看不到用户每天真实写的那部分数据。
2026-12-01 决策：现在就收口，不留到 M1 再补历史（越晚做，需要洗的分叉越多）。

映射唯一键：`tasks.client_uuid = f"legacy:{log_id}"`，与 0002 迁移**同一口径**，
所以「迁移搬过的行」和「桥接新写的行」永远指向同一个 task，不会翻倍。

事务边界：旧表先由 `repository` 自己 commit，桥接在**另一个** `UnitOfWork` 里做。
桥接失败绝不让用户这次操作报错（旧路径照常成功），漏下的交给启动时
`resync_links()` 或 `scripts/bridge_logs.py` 补齐——宁可延迟一致，不可回滚用户数据。

已知取舍（登记在 SYSTEM.md 技术债台账）：
  - `time_entries` 只在**新建**时补一条 `manual` 明细，后续 `duration_min` 增长只更新
    `tasks.spent_min`，不逐次追加明细（M1 切到 `/tasks` 后由 `POST /tasks/{id}/focus` 写明细）；
  - 内容级漂移（绕过接口直接改库/还原旧备份）不在启动路径处理，用 `--reconcile` 显式跑。
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.core.deps import get_current_user_id
from app.db import repository as repo
from app.db.models import API_SUBTASK_ORDER_BASE, Subtask, Task
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service

logger = logging.getLogger("workai.bridge")

# 与 0002_data_bridge 保持一致：改这里必须同时改迁移，否则新旧两套映射会打架
STATUS_MAP = {
    "done": "done",
    "doing": "doing",
    "todo": "todo",
    "blocked": "blocked",
    "note": "note",
}

BRIDGE_DEVICE = "legacy-bridge"
LEGACY_PREFIX = "legacy:"
# 启动自愈的上限：正常漂移只有几条，成千上万说明是首次启用或备份还原，改用脚本跑
MAX_STARTUP_FIX = 500


def legacy_key(log_id: int) -> str:
    return f"{LEGACY_PREFIX}{log_id}"


# ==========================================
# 值规范化：类型不对齐会让每次比较都判定「变了」，版本号白白涨
# ==========================================
def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _as_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()[:19]
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _clean_tags(raw: Any) -> List[str]:
    out: List[str] = []
    for item in raw or []:
        name = str(item).strip()[:40]
        if name and name not in out:
            out.append(name)
    return out[:12]


def desired_fields(log: Dict[str, Any]) -> Dict[str, Any]:
    """`log_entries` 一行 → `tasks` 期望字段（与 0002 迁移同一份映射）。"""
    log_id = int(log["id"])
    fields = {
        "title": (str(log.get("title") or "").strip() or "（旧记录无标题）")[:300],
        "detail": log.get("detail") or None,
        "status": STATUS_MAP.get(log.get("type"), "todo"),
        "priority": log.get("priority") or "normal",
        "work_date": _as_date(log.get("date")) or date.today(),
        "due_date": _as_date(log.get("due_date")),
        "link": log.get("link") or None,
        "spent_min": int(log.get("duration_min") or 0),
        "started_at": _as_dt(log.get("start_time")),
        "ended_at": _as_dt(log.get("end_time")),
        "source": "template" if log.get("source_template_id") else "manual",
        "source_ref": str(log["source_template_id"]) if log.get("source_template_id") else None,
        "sort_order": log_id,
    }
    # TD-29：stop_timer 会清空旧表 start_time（legacy 语义），但 tasks.started_at
    # 是历史时间戳，不该跟着被清：start 为空时省略键，_diff 不比、保留已桥值。
    if not log.get("start_time"):
        fields.pop("started_at")
    return fields


def _diff(task: Task, fields: Dict[str, Any]) -> Dict[str, Any]:
    changed: Dict[str, Any] = {}
    for key, want in fields.items():
        if getattr(task, key, None) != want:
            changed[key] = want
    return changed


# ==========================================
# 子任务：legacy `subtasks.log_id` ↔ `task_subtasks.sort_order`
# ==========================================
def _sync_subtasks(uow: UnitOfWork, task: Task, legacy_subs: List[Dict[str, Any]], owner_id: int) -> bool:
    wanted = {int(s["id"]): s for s in legacy_subs if s.get("id") is not None}
    current = {int(s.sort_order or 0): s for s in task.subtasks}
    changed = False

    for order, sub in wanted.items():
        title = str(sub.get("title") or "").strip()[:300]
        done = bool(sub.get("done"))
        row = current.get(order)
        if row is None:
            task.subtasks.append(
                Subtask(
                    title=title,
                    done=done,
                    sort_order=order,
                    owner_id=owner_id,
                    completed_at=now_utc() if done else None,
                )
            )
            changed = True
            continue
        if row.title != title or bool(row.done) != done:
            row.title = title
            row.done = done
            row.completed_at = now_utc() if done else None
            changed = True

    for order, row in current.items():
        # TD-32 守卫：>= API_SUBTASK_ORDER_BASE 的行属新 API（/tasks 子任务端点），
        # 不在桥的键空间里，全量对账不得删它们——否则桥接任务上的任一 legacy 写
        # 会把用户新建的子任务静默清掉（工作中心 §四.11）。
        if order not in wanted and order < API_SUBTASK_ORDER_BASE:
            task.subtasks.remove(row)
            changed = True

    if changed:
        task.version += 1
        uow.session.flush()
        # 聚合内变更单独记一条：子任务不是 tasks 的列，混进字段 patch 会让对端误判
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
            device_id=BRIDGE_DEVICE,
        )
    return changed


# ==========================================
# 主入口
# ==========================================
def sync_log(log_id: int) -> str:
    """把一条 `log_entries` 的当前状态映射进 tasks + change_log。

    返回 created / updated / unchanged / absent，供调用方与压测断言使用。
    幂等：重复执行不产生第二条 task，也不产生新版本（除非内容确实变了）。
    """
    log = repo.get_log(log_id)
    if log is None:
        return remove_log(log_id)

    owner_id = get_current_user_id()
    key = legacy_key(int(log_id))
    tags = _clean_tags(log.get("tags"))
    project_name = str(log.get("project") or "").strip()[:120]

    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(key, owner_id)
        fields = desired_fields(log)

        if task is None:
            raw: Dict[str, Any] = {**fields, "client_uuid": key, "tags": tags}
            if project_name:
                raw["project"] = project_name
            created = task_service.create_from_raw(uow, owner_id, raw, device_id=BRIDGE_DEVICE)
            task = uow.tasks.get(int(created["id"]), owner_id)
            action = "created"
        else:
            action = "unchanged"
            patch = _diff(task, fields)
            if project_name:
                project = uow.projects.get_or_create_by_name(project_name, owner_id)
                if project is not None and task.project_id != project.id:
                    patch["project_id"] = project.id
            if set(tags) != set(task.tags or []):
                patch["tags"] = tags
            if patch:
                task_service.update_from_raw(uow, owner_id, task.id, patch, device_id=BRIDGE_DEVICE)
                action = "updated"
                task = uow.tasks.get(task.id, owner_id) or task

        if task is not None and _sync_subtasks(uow, task, list(log.get("subtasks") or []), owner_id):
            action = "updated"
        return action


def remove_log(log_id: int) -> str:
    """旧记录被删 → 对应 task 软删 + 墓碑变更（绝不硬删，M6 才归档）。"""
    owner_id = get_current_user_id()
    with UnitOfWork() as uow:
        task = uow.tasks.get_by_client_uuid(legacy_key(int(log_id)), owner_id)
        if task is None:
            return "absent"
        if task.deleted_at is not None:
            return "unchanged"
        task_service.delete_task(uow, owner_id, task.id, device_id=BRIDGE_DEVICE)
        return "deleted"


# repository 的挂钩点：桥接异常不能污染用户这次操作
def on_log_written(log_id: int) -> None:
    try:
        sync_log(log_id)
    except Exception:  # noqa: BLE001
        logger.exception("日志桥接失败 log_id=%s（启动自愈或 bridge_logs.py 会补）", log_id)


def on_log_removed(log_id: int) -> None:
    try:
        remove_log(log_id)
    except Exception:  # noqa: BLE001
        logger.exception("日志删除桥接失败 log_id=%s", log_id)


# ==========================================
# 漂移检测与自愈
# ==========================================
def _log_ids() -> set[int]:
    conn = repo.get_connection()
    try:
        return {int(r[0]) for r in conn.execute("SELECT id FROM log_entries")}
    finally:
        conn.close()


def drift() -> Dict[str, List[int]]:
    """返回 missing / orphan / tombstoned 三个桶。

    - `missing`：有 log 没 task（任何形态的 task 都没有）→ 真缺桥，要补。
    - `orphan`：log 已消失但 task **还可见** → 真孤儿，要补墓碑。
    - `tombstoned`：log 已消失且 task 也已是墓碑 → **已收敛的终态**，不算漂移。

    为什么要把墓碑从 orphan 里剔出去（2026-12-01 实测踩过）：桥接的删除语义是「软删留
    墓碑」，所以下游永远看得到这条删除。把墓碑也算成孤儿会让对账**永久红灯**——用户只要
    删过一条旧记录，`quality_gate.py` 就再也绿不了（实际就是这在生产库上触发的）；而
    `resync_links()` 每次启动都要为每一条历史墓碑白跑一个事务，浪费随使用量单调增长。
    真正的坏案（绕过接口直接 `DELETE FROM log_entries`）不会留下墓碑，task 仍然可见，
    依旧会被 `orphan` 抓到——收窄口径没有降低检出率。
    """
    from app.db.engine import session_scope

    log_ids = _log_ids()
    bridged: set[int] = set()
    deleted: set[int] = set()
    with session_scope() as session:
        for uuid, deleted_at in session.execute(
            select(Task.client_uuid, Task.deleted_at).where(Task.client_uuid.like(f"{LEGACY_PREFIX}%"))
        ).all():
            try:
                legacy_id = int(str(uuid).split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            (deleted if deleted_at is not None else bridged).add(legacy_id)
    return {
        "missing": sorted(log_ids - bridged - deleted),
        "orphan": sorted(bridged - log_ids),
        "tombstoned": sorted(deleted - log_ids),
    }


def resync_links(limit: Optional[int] = MAX_STARTUP_FIX) -> Dict[str, int]:
    """只补结构性漂移（缺桥 / 孤儿），不做内容比对——快，可放启动路径。"""
    gaps = drift()
    created = deleted = 0
    missing = gaps["missing"] if limit is None else gaps["missing"][:limit]
    for log_id in missing:
        if sync_log(log_id) == "created":
            created += 1
    for log_id in gaps["orphan"] if limit is None else gaps["orphan"][:limit]:
        if remove_log(log_id) == "deleted":
            deleted += 1
    if gaps["missing"] and limit is not None and len(gaps["missing"]) > limit:
        logger.warning(
            "待桥接 %s 条超过启动上限 %s，请跑 scripts/bridge_logs.py --all", len(gaps["missing"]), limit
        )
    return {"scanned": len(missing) + len(gaps["orphan"]), "created": created, "deleted": deleted}


def reconcile() -> Dict[str, int]:
    """内容级全量比对（慢）：绕过接口直接改库、还原旧备份后用这个。"""
    counts = {"created": 0, "updated": 0, "unchanged": 0, "absent": 0}
    for log_id in sorted(_log_ids()):
        outcome = sync_log(log_id)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
