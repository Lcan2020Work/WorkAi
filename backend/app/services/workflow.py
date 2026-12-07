"""工作流规则引擎：触发器 → 条件 → 动作。

在 logs 路由的关键节点调用 evaluate()，命中规则则直接落库执行动作，
并写入 workflow_events 供前端「自动化」页展示运行历史。
create_log 动作直接走 repository，不会再触发引擎，天然避免递归。
"""

from datetime import datetime
from typing import Any, Optional

from app.db import repository as repo
from app.db.session import get_connection

# 触发器 / 动作的中文描述，供事件消息与前端展示
TRIGGER_LABELS = {
    "log_created": "记录创建时",
    "log_updated": "记录更新时",
    "type_changed": "状态流转时",
    "timer_stopped": "计时结束时",
    "focus_added": "专注写入时",
}

ACTION_LABELS = {
    "set_type": "设置状态",
    "set_priority": "设置优先级",
    "add_tag": "添加标签",
    "add_subtask": "添加子任务",
    "create_log": "创建新记录",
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


def conditions_match(conditions: dict[str, Any], log: dict[str, Any]) -> bool:
    """条件全部满足（AND）才命中；空条件视为恒真。"""
    checks = (
        ("type", lambda c, l: l.get("type") == c),
        ("priority", lambda c, l: l.get("priority") == c),
        ("project_contains", lambda c, l: c.lower() in (l.get("project") or "").lower()),
        ("title_contains", lambda c, l: c.lower() in (l.get("title") or "").lower()),
        ("tag", lambda c, l: c in (l.get("tags") or [])),
        ("min_duration_min", lambda c, l: (l.get("duration_min") or 0) >= c),
    )
    for key, check in checks:
        expected = conditions.get(key)
        if expected in (None, ""):
            continue
        if not check(expected, log):
            return False
    return True


def describe_action(action: dict[str, Any]) -> str:
    kind = action.get("kind", "")
    label = ACTION_LABELS.get(kind, kind)
    if kind == "create_log":
        return f"{label}「{action.get('title') or action.get('value') or '未命名'}」"
    return f"{label} → {action.get('value', '')}".rstrip(" →")


def _push_notification(action: dict[str, Any], log: dict[str, Any], rule: Optional[dict]) -> None:
    """TD-07：notify 不再空转——写入 notifications（提醒中心的数据源）。

    引擎跑在 legacy sqlite3 连接上（与 repo 同一套 get_connection），
    这里沿用同一风格：直插 + commit，不走 SQLAlchemy 会话。
    """
    log_title = str(log.get("title") or "")
    rule_name = str((rule or {}).get("name") or "")
    title = str(action.get("value") or f"提醒：{log_title}")[:200]
    body = f"记录「{log_title}」命中规则「{rule_name}」"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_connection()
    conn.execute(
        "INSERT INTO notifications(level, title, body, source_type, source_id, created_at, updated_at) "
        "VALUES ('info', ?, ?, 'workflow', ?, ?, ?)",
        (title, body, str((rule or {}).get("id") or ""), now, now),
    )
    conn.commit()


def apply_action(action: dict[str, Any], log: dict[str, Any], rule: Optional[dict] = None) -> Optional[str]:
    """执行单个动作，返回事件描述；无法执行时返回 None。"""
    kind = action.get("kind", "")
    log_id = log.get("id")
    value = action.get("value", "")
    if kind == "set_type" and value:
        repo.update_log(log_id, type=value)
    elif kind == "set_priority" and value:
        repo.update_log(log_id, priority=value)
    elif kind == "add_tag" and value:
        tags = list(log.get("tags") or [])
        if value not in tags:
            tags.append(value)
            repo.update_log(log_id, tags=tags)
    elif kind == "add_subtask" and value:
        repo.add_subtask(log_id, value)
    elif kind == "create_log":
        title = action.get("title") or value
        if not title:
            return None
        repo.add_log(
            title,
            action.get("type") or "todo",
            project=action.get("project") or "",
        )
    elif kind == "notify":
        _push_notification(action, log, rule)  # TD-07：落 notifications，不再空转
    else:
        return None
    return f"记录「{log.get('title')}」：{describe_action(action)}"


def dry_run(rule: dict[str, Any], log: Optional[dict[str, Any]]) -> dict[str, Any]:
    """试运行：对样本记录评估条件与动作，不落库。"""
    normalized = _normalize_rule(rule)
    if log is None:
        return {"matched": False, "actions": [], "reason": "暂无记录可用于试运行"}
    if not conditions_match(normalized["conditions"], log):
        return {
            "matched": False,
            "sample_log_id": log.get("id"),
            "sample_log_title": log.get("title"),
            "actions": [],
            "reason": "条件未命中样本记录",
        }
    return {
        "matched": True,
        "sample_log_id": log.get("id"),
        "sample_log_title": log.get("title"),
        "actions": [describe_action(a) for a in normalized["actions"]],
        "reason": "",
    }


def evaluate(event: str, log: Optional[dict[str, Any]]) -> list[str]:
    """在业务节点触发：执行所有命中规则，返回事件消息列表。"""
    if not log:
        return []
    messages: list[str] = []
    for raw in repo.list_rules():
        rule = _normalize_rule(raw)
        if not rule["active"] or rule["trigger"] != event:
            continue
        if not conditions_match(rule["conditions"], log):
            continue
        fired: list[str] = []
        for action in rule["actions"]:
            message = apply_action(action, log, rule)
            if message:
                fired.append(message)
        if not fired:
            continue
        repo.touch_rule_run(rule["id"])
        for message in fired:
            repo.add_workflow_event(rule["id"], rule["name"], message)
            messages.append(f"[{rule['name']}] {message}")
        # set_type / add_tag 等动作可能改变记录，重新读取供后续规则匹配
        refreshed = repo.get_log(log["id"])
        if refreshed:
            log = refreshed
    return messages
