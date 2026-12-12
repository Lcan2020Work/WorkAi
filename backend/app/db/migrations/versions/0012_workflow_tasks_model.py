"""0012：自动化规则迁 tasks 模型（TD-32）。

把存量 workflow_rules 的旧词表翻到 tasks 口径（纯数据迁移，无 DDL）：

- trigger：`log_created/log_updated/type_changed` → `task_created/task_updated/status_changed`
  （`timer_stopped` / `focus_added` 名字不变）；
- conditions：`type` → `status`；`min_duration_min` → `min_spent_min`；
- actions：`set_type` → `set_status`、`create_log` → `create_task`；
  `create_log` 自带的 `type` 字段 → `status`。

`workflow_rules` 是 legacy 表（`repository.init_db()` 建、不在 SQLAlchemy 模型里，
env.py 已屏蔽）——空库或未建表时直接跳过。映射只认「旧词」，重复执行幂等；
downgrade 用反向映射还原。

Revision ID: 0012_workflow_tasks_model
Revises: 0011_schedule_recurrences
"""

import json
from typing import Any

import sqlalchemy as sa
from alembic import context, op

revision = "0012_workflow_tasks_model"
down_revision = "0011_schedule_recurrences"
branch_labels = None
depends_on = None

_TRIGGERS = {
    "log_created": "task_created",
    "log_updated": "task_updated",
    "type_changed": "status_changed",
}
_CONDITION_KEYS = {"type": "status", "min_duration_min": "min_spent_min"}
_ACTION_KINDS = {"set_type": "set_status", "create_log": "create_task"}


def _load(raw: Any, fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _flip_keys(data: dict, key_map: dict[str, str]) -> dict:
    return {key_map.get(key, key): value for key, value in data.items()}


def _flip_actions(actions: list, kind_map: dict[str, str], field_map: dict[str, str]) -> list:
    out = []
    for action in actions:
        if not isinstance(action, dict):
            out.append(action)
            continue
        item = dict(action)
        item["kind"] = kind_map.get(item.get("kind"), item.get("kind"))
        for old, new in field_map.items():
            if old in item:
                item[new] = item.pop(old)
        out.append(item)
    return out


def _rewrite(
    trigger_map: dict[str, str],
    condition_map: dict[str, str],
    action_map: dict[str, str],
    field_map: dict[str, str],
) -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("workflow_rules"):
        return
    columns = {col["name"] for col in inspector.get_columns("workflow_rules")}
    if {"trigger", "conditions", "actions"} - columns:
        return  # 审计用例里的最小壳表（只有 id/name/last_run_at），无从改写
    rows = bind.execute(
        sa.text("SELECT id, trigger, conditions, actions FROM workflow_rules")
    ).mappings().all()
    for row in rows:
        conditions = _flip_keys(_load(row["conditions"], {}), condition_map)
        actions = _flip_actions(_load(row["actions"], []), action_map, field_map)
        bind.execute(
            sa.text(
                "UPDATE workflow_rules SET trigger = :t, conditions = :c, actions = :a"
                " WHERE id = :id"
            ),
            {
                "t": trigger_map.get(row["trigger"], row["trigger"]),
                "c": json.dumps(conditions, ensure_ascii=False),
                "a": json.dumps(actions, ensure_ascii=False),
                "id": row["id"],
            },
        )


def upgrade() -> None:
    if context.is_offline_mode():  # 数据迁移无法离线渲染，直接跳过
        return
    _rewrite(_TRIGGERS, _CONDITION_KEYS, _ACTION_KINDS, {"type": "status"})


def downgrade() -> None:
    if context.is_offline_mode():
        return
    _rewrite(
        {v: k for k, v in _TRIGGERS.items()},
        {v: k for k, v in _CONDITION_KEYS.items()},
        {v: k for k, v in _ACTION_KINDS.items()},
        {"status": "type"},
    )