"""工作流规则引擎：触发器 → 条件 → 动作（TD-32：模型已迁 tasks）。

在 tasks 路由的关键节点调用 evaluate()，命中规则则在**同一个 UnitOfWork** 内
经任务服务执行动作，并写 workflow_events 供前端「自动化」页展示运行历史。

事务纪律（TD-32）：
- 规则/事件表仍是 legacy 表（repository 建、不在同步模型里），但**写必须走
  `uow.session`**——请求事务未提交时另开 sqlite3 连接写库会撞 `SQLITE_BUSY`；
- `create_task` 动作直接调任务服务、不经过路由，天然不会递归触发引擎；
- 单个动作失败只记日志、不拖垮用户这次操作（与旧实现「规则失败不回滚主写入」同口径，
  但现在连主写入的事务也不会被污染）。
"""

import logging
from typing import Any, Optional

from sqlalchemy import text

from app.db import repository as repo
from app.db.models import Notification
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.work import service as task_service

logger = logging.getLogger("workai.workflow")

# 触发器 / 动作的中文描述，供事件消息与前端展示
TRIGGER_LABELS = {
    "task_created": "任务创建时",
    "task_updated": "任务更新时",
    "status_changed": "状态流转时",
    "timer_stopped": "计时结束时",
    "focus_added": "专注写入时",
}

ACTION_LABELS = {
    "set_status": "设置状态",
    "set_priority": "设置优先级",
    "add_tag": "添加标签",
    "add_subtask": "添加子任务",
    "create_task": "创建新任务",
    "notify": "发送提醒",
}


def _normalize_rule(rule: dict[str, Any]) -> dict[str, Any]:
    """把 pydantic 模型 / dict 统一成引擎内部 dict 结构。"""
    conditions = rule.get("conditions") or {}
    actions = rule.get("actions") or []
    if hasattr(conditions, "model_dump"):
        conditions = conditions.model_dump(exclude_none=True)
    normalized_actions = []
    for action in actions:
        item = action.model_dump(exclude_none=True) if hasattr(action, "model_dump") else dict(action)
        normalized_actions.append(item)
    return {
        "id": rule.get("id"),
        "name": rule.get("name", "未命名规则"),
        "trigger": rule.get("trigger"),
        "conditions": {k: v for k, v in conditions.items() if v not in (None, "")},
        "actions": normalized_actions,
        "active": rule.get("active", 1),
    }


def conditions_match(conditions: dict[str, Any], task: dict[str, Any]) -> bool:
    """条件全部满足（AND）才命中；空条件视为恒真。

    `task` 是 `task_service.serialize()` 的输出（含 status/project/tags/spent_min），
    不依赖 ORM 对象，dry-run 与真实求值共用同一份判断。
    """
    checks = (
        ("status", lambda c, t: t.get("status") == c),
        ("priority", lambda c, t: t.get("priority") == c),
        ("project_contains", lambda c, t: c.lower() in (t.get("project") or "").lower()),
        ("title_contains", lambda c, t: c.lower() in (t.get("title") or "").lower()),
        ("tag", lambda c, t: c in (t.get("tags") or [])),
        ("min_spent_min", lambda c, t: (t.get("spent_min") or 0) >= c),
    )
    for key, check in checks:
        expected = conditions.get(key)
        if expected in (None, ""):
            continue
        if not check(expected, task):
            return False
    return True


def describe_action(action: dict[str, Any]) -> str:
    kind = action.get("kind", "")
    label = ACTION_LABELS.get(kind, kind)
    if kind == "create_task":
        return f"{label}「{action.get('title') or action.get('value') or '未命名'}」"
    return f"{label} → {action.get('value', '')}".rstrip(" →")


def _push_notification(
    uow: UnitOfWork, action: dict[str, Any], task: dict[str, Any], rule: Optional[dict], owner_id: int
) -> None:
    """TD-07：notify 写入 notifications（提醒中心的数据源）。

    TD-32 起改走 `uow.session`（与主操作同事务）：引擎跑在请求的事务里，
    另开 sqlite3 连接写库会与未提交的写事务互相等锁。
    """
    task_title = str(task.get("title") or "")
    rule_name = str((rule or {}).get("name") or "")
    uow.session.add(
        Notification(
            user_id=owner_id,
            level="info",
            title=str(action.get("value") or f"提醒：{task_title}")[:200],
            body=f"任务「{task_title}」命中规则「{rule_name}」",
            source_type="workflow",
            source_id=str((rule or {}).get("id") or ""),
        )
    )


def _apply_action(
    uow: UnitOfWork,
    action: dict[str, Any],
    task: dict[str, Any],
    rule: Optional[dict],
    *,
    owner_id: int,
    actor_id: Optional[int],
    device_id: Optional[str],
) -> Optional[str]:
    """执行单个动作，返回事件描述；无法执行时返回 None。"""
    kind = action.get("kind", "")
    task_id = task.get("id")
    value = str(action.get("value") or "")
    if kind == "set_status" and value:
        task_service.update_task(uow, owner_id, task_id, {"status": value}, device_id=device_id)
    elif kind == "set_priority" and value:
        task_service.update_task(uow, owner_id, task_id, {"priority": value}, device_id=device_id)
    elif kind == "add_tag" and value:
        tags = list(task.get("tags") or [])
        if value not in tags:
            tags.append(value)
            task_service.update_task(uow, owner_id, task_id, {}, tags=tags, device_id=device_id)
    elif kind == "add_subtask" and value:
        task_service.add_subtask(uow, owner_id, task_id, value, device_id=device_id)
    elif kind == "create_task":
        title = action.get("title") or value
        if not title:
            return None
        task_service.create_from_raw(
            uow,
            owner_id,
            {
                "title": title,
                "status": action.get("status") or "todo",
                "project": action.get("project") or "",
            },
            actor_id=actor_id,
            device_id=device_id,
        )
    elif kind == "notify":
        _push_notification(uow, action, task, rule, owner_id)
    else:
        return None
    return f"任务「{task.get('title')}」：{describe_action(action)}"


def _touch_rule_run(uow: UnitOfWork, rule_id: int) -> None:
    uow.session.execute(
        text(
            "UPDATE workflow_rules SET run_count = COALESCE(run_count, 0) + 1,"
            " last_run_at = :now WHERE id = :rid"
        ),
        {"now": now_utc().strftime("%Y-%m-%d %H:%M:%S"), "rid": rule_id},
    )


def _add_event(uow: UnitOfWork, rule_id: int, rule_name: str, message: str) -> None:
    uow.session.execute(
        text(
            "INSERT INTO workflow_events (rule_id, rule_name, message)"
            " VALUES (:rid, :name, :msg)"
        ),
        {"rid": rule_id, "name": rule_name, "msg": message},
    )


def dry_run(rule: dict[str, Any], task: Optional[dict[str, Any]]) -> dict[str, Any]:
    """试运行：对样本任务评估条件与动作，不落库。"""
    normalized = _normalize_rule(rule)
    if task is None:
        return {"matched": False, "actions": [], "reason": "暂无任务可用于试运行"}
    if not conditions_match(normalized["conditions"], task):
        return {
            "matched": False,
            "sample_task_id": task.get("id"),
            "sample_task_title": task.get("title"),
            "actions": [],
            "reason": "条件未命中样本任务",
        }
    return {
        "matched": True,
        "sample_task_id": task.get("id"),
        "sample_task_title": task.get("title"),
        "actions": [describe_action(a) for a in normalized["actions"]],
        "reason": "",
    }


def evaluate(
    uow: UnitOfWork,
    event: str,
    task: Optional[dict[str, Any]],
    *,
    owner_id: int,
    actor_id: Optional[int] = None,
    device_id: Optional[str] = None,
) -> list[str]:
    """在业务节点触发：执行所有命中规则，返回事件消息列表。"""
    if not task:
        return []
    messages: list[str] = []
    for raw in repo.list_rules():
        rule = _normalize_rule(raw)
        if not rule["active"] or rule["trigger"] != event:
            continue
        if not conditions_match(rule["conditions"], task):
            continue
        fired: list[str] = []
        for action in rule["actions"]:
            try:
                message = _apply_action(
                    uow,
                    action,
                    task,
                    rule,
                    owner_id=owner_id,
                    actor_id=actor_id,
                    device_id=device_id,
                )
            except Exception:  # noqa: BLE001 —— 一条坏规则不能把用户的主操作打成 500
                logger.exception(
                    "规则「%s」动作 %s 执行失败（已跳过）", rule["name"], action.get("kind")
                )
                continue
            if message:
                fired.append(message)
        if not fired:
            continue
        _touch_rule_run(uow, rule["id"])
        for message in fired:
            _add_event(uow, rule["id"], rule["name"], message)
            messages.append(f"[{rule['name']}] {message}")
        # set_status / add_tag 等动作可能改变任务，重新读取供后续规则匹配
        refreshed = uow.tasks.get_any(task["id"])
        if refreshed is not None:
            task = task_service.serialize(refreshed)
    return messages