"""数据访问层：sqlite3 标准库实现，repository 模式。

TD-32 退役后本文件只剩**只读查询与模板/规则 CRUD**：legacy 写函数与双写桥挂钩
已全部移除（任务实体走 SQLAlchemy + `app/modules/work`，规则引擎走同一 UnitOfWork）。
`log_entries/subtasks` 是冻结的历史快照，只供 `GET /logs` 回看。
"""

import json
import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from app.db.session import get_connection

LOG_TYPES = ("done", "doing", "todo", "blocked", "note")
PRIORITIES = ("urgent", "important", "normal")

# 旧库增量迁移：逐条尝试，列已存在则跳过
_MIGRATIONS = (
    "ALTER TABLE log_entries ADD COLUMN start_time TEXT",
    "ALTER TABLE log_entries ADD COLUMN end_time TEXT",
    "ALTER TABLE log_entries ADD COLUMN duration_min INTEGER DEFAULT 0",
    "ALTER TABLE log_entries ADD COLUMN due_date TEXT",
    "ALTER TABLE log_entries ADD COLUMN link TEXT",
    "ALTER TABLE log_entries ADD COLUMN tags TEXT DEFAULT '[]'",
    "ALTER TABLE log_entries ADD COLUMN source_template_id INTEGER",
)


def init_db() -> None:
    conn = get_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS log_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                project TEXT,
                title TEXT NOT NULL,
                detail TEXT,
                type TEXT CHECK(type IN ('done', 'doing', 'todo', 'blocked', 'note')),
                priority TEXT DEFAULT 'normal',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        for sql in _MIGRATIONS:
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass  # 列已存在
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS subtasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                done INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                type TEXT DEFAULT 'todo',
                project TEXT DEFAULT '',
                priority TEXT DEFAULT 'normal',
                recur TEXT CHECK(recur IN ('daily', 'weekly')),
                weekday INTEGER,
                active INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workflow_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                trigger TEXT NOT NULL,
                conditions TEXT DEFAULT '{}',
                actions TEXT DEFAULT '[]',
                active INTEGER DEFAULT 1,
                run_count INTEGER DEFAULT 0,
                last_run_at TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workflow_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id INTEGER,
                rule_name TEXT,
                message TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def today_str() -> str:
    return date.today().strftime("%Y-%m-%d")


# ==========================================
# 子任务
# ==========================================
def _subtasks_map(conn: sqlite3.Connection, log_ids: list[int]) -> dict[int, list[dict]]:
    if not log_ids:
        return {}
    marks = ",".join("?" * len(log_ids))
    rows = conn.execute(
        f"SELECT * FROM subtasks WHERE log_id IN ({marks}) ORDER BY created_at, id", log_ids
    ).fetchall()
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row["log_id"], []).append(dict(row))
    return result


def _enrich(row: sqlite3.Row, subtasks: list[dict]) -> dict[str, Any]:
    log = dict(row)
    try:
        log["tags"] = json.loads(log.get("tags") or "[]")
    except (json.JSONDecodeError, TypeError):
        log["tags"] = []
    log["subtasks"] = subtasks
    return log


# ---------- 旧记录只读查询 ----------
def list_logs(
    date_filter: Optional[str] = None,
    type_filter: Optional[str] = None,
    project: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM log_entries WHERE 1 = 1"
    params: list[Any] = []
    if date_filter:
        sql += " AND date = ?"
        params.append(date_filter)
    if type_filter:
        sql += " AND type = ?"
        params.append(type_filter)
    if project:
        sql += " AND project LIKE ?"
        params.append(f"%{project}%")
    if tag:
        sql += " AND tags LIKE ?"
        params.append(f'%"{tag}"%')
    sql += " ORDER BY date DESC, created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    conn = get_connection()
    try:
        rows = conn.execute(sql, params).fetchall()
        subs = _subtasks_map(conn, [r["id"] for r in rows])
        return [_enrich(r, subs.get(r["id"], [])) for r in rows]
    finally:
        conn.close()


# ==========================================
# 统计（只读）
# ==========================================
def get_today_stats() -> dict[str, Any]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT type, COUNT(*) AS cnt FROM log_entries WHERE date = ? GROUP BY type",
            (today_str(),),
        ).fetchall()
        by_type: dict[str, int] = {t: 0 for t in LOG_TYPES}
        total = 0
        for row in rows:
            by_type[row["type"]] = row["cnt"]
            total += row["cnt"]
        focus = conn.execute(
            "SELECT COALESCE(SUM(duration_min), 0) AS f FROM log_entries WHERE date = ?",
            (today_str(),),
        ).fetchone()["f"]
        return {"total": total, "by_type": by_type, "focus_min": focus}
    finally:
        conn.close()


def get_week_stats() -> dict[str, Any]:
    conn = get_connection()
    try:
        days = []
        for i in range(6, -1, -1):
            d = (date.today() - timedelta(days=i)).strftime("%Y-%m-%d")
            row = conn.execute(
                "SELECT COUNT(*) AS total, SUM(type = 'done') AS done,"
                " COALESCE(SUM(duration_min), 0) AS focus FROM log_entries WHERE date = ?",
                (d,),
            ).fetchone()
            days.append(
                {"date": d, "total": row["total"], "done": row["done"] or 0, "focus_min": row["focus"]}
            )
        week_start = (date.today() - timedelta(days=6)).strftime("%Y-%m-%d")
        rows = conn.execute(
            "SELECT type, COUNT(*) AS cnt FROM log_entries WHERE date >= ? GROUP BY type",
            (week_start,),
        ).fetchall()
        by_type: dict[str, int] = {t: 0 for t in LOG_TYPES}
        for row in rows:
            by_type[row["type"]] = row["cnt"]
        return {
            "days": days,
            "by_type": by_type,
            "focus_total": sum(d["focus_min"] for d in days),
        }
    finally:
        conn.close()


# ==========================================
# 重复任务模板
# ==========================================
def list_templates() -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM templates ORDER BY id").fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def add_template(
    title: str,
    recur: str,
    log_type: str = "todo",
    project: str = "",
    priority: str = "normal",
    weekday: Optional[int] = None,
) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO templates (title, type, project, priority, recur, weekday)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (title, log_type, project, priority, recur, weekday),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def update_template(template_id: int, **fields: Any) -> bool:
    allowed = {"title", "type", "project", "priority", "recur", "weekday", "active"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    conn = get_connection()
    try:
        cursor = conn.execute(f"UPDATE templates SET {sets} WHERE id = ?", (*updates.values(), template_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_template(template_id: int) -> bool:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ==========================================
# 工作流规则（自动化引擎）
# ==========================================
def _rule_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    rule = dict(row)
    for field, fallback in (("conditions", {}), ("actions", [])):
        try:
            rule[field] = json.loads(rule.get(field) or json.dumps(fallback))
        except (json.JSONDecodeError, TypeError):
            rule[field] = fallback
    return rule


def list_rules() -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM workflow_rules ORDER BY id").fetchall()
        return [_rule_to_dict(row) for row in rows]
    finally:
        conn.close()


def get_rule(rule_id: int) -> Optional[dict[str, Any]]:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM workflow_rules WHERE id = ?", (rule_id,)).fetchone()
        return _rule_to_dict(row) if row else None
    finally:
        conn.close()


def add_rule(name: str, trigger: str, conditions: dict, actions: list) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO workflow_rules (name, trigger, conditions, actions) VALUES (?, ?, ?, ?)",
            (
                name,
                trigger,
                json.dumps(conditions, ensure_ascii=False),
                json.dumps(actions, ensure_ascii=False),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def update_rule(rule_id: int, **fields: Any) -> bool:
    allowed = {"name", "trigger", "conditions", "actions", "active"}
    updates: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in allowed or value is None:
            continue
        if key in ("conditions", "actions"):
            updates[key] = json.dumps(value, ensure_ascii=False)
        elif key == "active":
            updates[key] = 1 if value else 0
        else:
            updates[key] = value
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    conn = get_connection()
    try:
        cursor = conn.execute(f"UPDATE workflow_rules SET {sets} WHERE id = ?", (*updates.values(), rule_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_rule(rule_id: int) -> bool:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM workflow_rules WHERE id = ?", (rule_id,))
        conn.execute("DELETE FROM workflow_events WHERE rule_id = ?", (rule_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def list_workflow_events(limit: int = 50) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM workflow_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def clear_workflow_events() -> int:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM workflow_events")
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


# ==========================================
# 工作流规则（自动化引擎）
# ==========================================
def _rule_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    rule = dict(row)
    for field, fallback in (("conditions", {}), ("actions", [])):
        try:
            rule[field] = json.loads(rule.get(field) or json.dumps(fallback))
        except (json.JSONDecodeError, TypeError):
            rule[field] = fallback
    return rule


def list_rules() -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM workflow_rules ORDER BY id").fetchall()
        return [_rule_to_dict(row) for row in rows]
    finally:
        conn.close()


def get_rule(rule_id: int) -> Optional[dict[str, Any]]:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM workflow_rules WHERE id = ?", (rule_id,)).fetchone()
        return _rule_to_dict(row) if row else None
    finally:
        conn.close()


def add_rule(name: str, trigger: str, conditions: dict, actions: list) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO workflow_rules (name, trigger, conditions, actions)"
            " VALUES (?, ?, ?, ?)",
            (
                name,
                trigger,
                json.dumps(conditions, ensure_ascii=False),
                json.dumps(actions, ensure_ascii=False),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def update_rule(rule_id: int, **fields: Any) -> bool:
    allowed = {"name", "trigger", "conditions", "actions", "active"}
    updates: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in allowed or value is None:
            continue
        if key in ("conditions", "actions"):
            updates[key] = json.dumps(value, ensure_ascii=False)
        elif key == "active":
            updates[key] = 1 if value else 0
        else:
            updates[key] = value
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    conn = get_connection()
    try:
        cursor = conn.execute(
            f"UPDATE workflow_rules SET {sets} WHERE id = ?", (*updates.values(), rule_id)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_rule(rule_id: int) -> bool:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM workflow_rules WHERE id = ?", (rule_id,))
        conn.execute("DELETE FROM workflow_events WHERE rule_id = ?", (rule_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def touch_rule_run(rule_id: int) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE workflow_rules SET run_count = COALESCE(run_count, 0) + 1,"
            " last_run_at = ? WHERE id = ?",
            (_now_str(), rule_id),
        )
        conn.commit()
    finally:
        conn.close()


def add_workflow_event(rule_id: Optional[int], rule_name: str, message: str) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO workflow_events (rule_id, rule_name, message) VALUES (?, ?, ?)",
            (rule_id, rule_name, message),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def list_workflow_events(limit: int = 50) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM workflow_events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def clear_workflow_events() -> int:
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM workflow_events")
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()
