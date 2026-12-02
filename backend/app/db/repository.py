"""数据访问层：sqlite3 标准库实现，repository 模式。

写函数末尾的 `_bridge_write` / `_bridge_delete` 是**双写桥挂钩**（需求 13）：
旧表写完立刻把同一份状态映射进 `tasks` + `change_log`，否则跨设备/线上看到的
是与总览完全不同的世界。实现见 `app/services/log_bridge.py`。
"""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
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


def _now_str() -> str:
    # TD-29：时间戳一律 UTC（ADR-011，与 models/base.now_utc 同口径）。
    # 原来写本地时间字符串，被 0002/桥接当 naive UTC 搬运后快 8 小时；
    # 本地日历日语义走 today_str()，不混进时间戳。历史脏行由 0005 清洗。
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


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


# ---------- 双写桥挂钩 ----------
# 放在 repository 而不是路由层：模板生成、工作流动作、AI 落库都直接调这里，
# 挂钩在唯一的写入口上才不会漏。
# 调用时旧表已 commit（不持有写锁），桥接用自己的会话，失败只记日志不回滚用户操作。
def _bridge_write(log_id: int) -> None:
    from app.services.log_bridge import on_log_written  # 延迟导入：避开 repository ↔ services 环

    on_log_written(int(log_id))


def _bridge_delete(log_id: int) -> None:
    from app.services.log_bridge import on_log_removed

    on_log_removed(int(log_id))


def _subtask_parent(conn: sqlite3.Connection, subtask_id: int) -> Optional[int]:
    """改/删子任务前先拿到父记录 id，否则桥接不知道要同步哪条 task。"""
    row = conn.execute("SELECT log_id FROM subtasks WHERE id = ?", (subtask_id,)).fetchone()
    return int(row["log_id"]) if row else None


def add_subtask(log_id: int, title: str) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO subtasks (log_id, title) VALUES (?, ?)", (log_id, title)
        )
        subtask_id = int(cursor.lastrowid)
        conn.commit()
        _bridge_write(log_id)
        return subtask_id
    finally:
        conn.close()


def update_subtask(subtask_id: int, title: Optional[str] = None, done: Optional[bool] = None) -> bool:
    updates: dict[str, Any] = {}
    if title is not None:
        updates["title"] = title
    if done is not None:
        updates["done"] = 1 if done else 0
    if not updates:
        return False
    sets = ", ".join(f"{key} = ?" for key in updates)
    conn = get_connection()
    try:
        parent = _subtask_parent(conn, subtask_id)
        cursor = conn.execute(
            f"UPDATE subtasks SET {sets} WHERE id = ?", (*updates.values(), subtask_id)
        )
        conn.commit()
        if parent is not None:
            _bridge_write(parent)
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_subtask(subtask_id: int) -> bool:
    conn = get_connection()
    try:
        parent = _subtask_parent(conn, subtask_id)
        cursor = conn.execute("DELETE FROM subtasks WHERE id = ?", (subtask_id,))
        conn.commit()
        if parent is not None:
            _bridge_write(parent)
        return cursor.rowcount > 0
    finally:
        conn.close()


# ==========================================
# 工作记录
# ==========================================
def add_log(
    title: str,
    log_type: str,
    detail: str = "",
    project: str = "",
    priority: str = "normal",
    due_date: str = "",
    link: str = "",
    tags: Optional[list[str]] = None,
    source_template_id: Optional[int] = None,
) -> int:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "INSERT INTO log_entries"
            " (date, title, type, detail, project, priority, due_date, link, tags, source_template_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                today_str(),
                title,
                log_type,
                detail,
                project,
                priority,
                due_date or None,
                link or None,
                json.dumps(tags or [], ensure_ascii=False),
                source_template_id,
            ),
        )
        log_id = int(cursor.lastrowid)
        conn.commit()
        _bridge_write(log_id)
        return log_id
    finally:
        conn.close()


def get_log(log_id: int) -> Optional[dict[str, Any]]:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM log_entries WHERE id = ?", (log_id,)).fetchone()
        if not row:
            return None
        return _enrich(row, _subtasks_map(conn, [log_id]).get(log_id, []))
    finally:
        conn.close()


def update_log(log_id: int, **fields: Any) -> bool:
    allowed = {"title", "type", "detail", "project", "priority", "due_date", "link"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    tags = fields.get("tags")
    conn = get_connection()
    try:
        if tags is not None:
            updates["tags"] = json.dumps(tags, ensure_ascii=False)
        if not updates:
            return conn.execute(
                "SELECT 1 FROM log_entries WHERE id = ?", (log_id,)
            ).fetchone() is not None
        sets = ", ".join(f"{key} = ?" for key in updates)
        cursor = conn.execute(
            f"UPDATE log_entries SET {sets} WHERE id = ?", (*updates.values(), log_id)
        )
        conn.commit()
        if cursor.rowcount > 0:
            _bridge_write(log_id)
        return cursor.rowcount > 0
    finally:
        conn.close()


def delete_log(log_id: int) -> bool:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM subtasks WHERE log_id = ?", (log_id,))
        cursor = conn.execute("DELETE FROM log_entries WHERE id = ?", (log_id,))
        conn.commit()
        if cursor.rowcount > 0:
            _bridge_delete(log_id)
        return cursor.rowcount > 0
    finally:
        conn.close()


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


def get_today_logs() -> list[dict[str, Any]]:
    return list_logs(date_filter=today_str(), limit=500)


def get_recent_logs(limit: int = 50) -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT date, type, title, detail FROM log_entries"
            " ORDER BY date DESC, created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_open_logs(limit: int = 100) -> list[dict[str, Any]]:
    """今日及更早的未完结事项（doing / todo / blocked），供晨间简报使用。"""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM log_entries WHERE date <= ? AND type IN ('doing', 'todo', 'blocked')"
            " ORDER BY date ASC, created_at ASC LIMIT ?",
            (today_str(), limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ==========================================
# 计时 / 专注时长
# ==========================================
def start_timer(log_id: int) -> bool:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "UPDATE log_entries SET start_time = ? WHERE id = ?", (_now_str(), log_id)
        )
        conn.commit()
        if cursor.rowcount > 0:
            _bridge_write(log_id)
        return cursor.rowcount > 0
    finally:
        conn.close()


def stop_timer(log_id: int) -> Optional[dict[str, Any]]:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT start_time, duration_min FROM log_entries WHERE id = ?", (log_id,)
        ).fetchone()
        if not row or not row["start_time"]:
            return None
        try:
            # 两端都按 UTC 算（TD-29）：只改 _now_str 不改这里，时长会错 8 小时。
            # 0005 前的历史本地串会算出负值 → max(1, ...) 兜底为 1 分钟。
            started = datetime.strptime(row["start_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            minutes = max(1, round((datetime.now(timezone.utc) - started).total_seconds() / 60))
        except ValueError:
            minutes = 0
        conn.execute(
            "UPDATE log_entries SET duration_min = COALESCE(duration_min, 0) + ?,"
            " start_time = NULL, end_time = ? WHERE id = ?",
            (minutes, _now_str(), log_id),
        )
        conn.commit()
        _bridge_write(log_id)
        return get_log(log_id)
    finally:
        conn.close()


def add_focus(log_id: int, minutes: int) -> Optional[dict[str, Any]]:
    conn = get_connection()
    try:
        cursor = conn.execute(
            "UPDATE log_entries SET duration_min = COALESCE(duration_min, 0) + ? WHERE id = ?",
            (minutes, log_id),
        )
        conn.commit()
        if cursor.rowcount:
            _bridge_write(log_id)
        return get_log(log_id) if cursor.rowcount else None
    finally:
        conn.close()


# ==========================================
# 统计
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
        cursor = conn.execute(
            f"UPDATE templates SET {sets} WHERE id = ?", (*updates.values(), template_id)
        )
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


def ensure_template_instances() -> int:
    """按重复规则生成今日缺失的模板任务，返回新建数量。"""
    today = today_str()
    weekday = date.today().weekday()
    created = 0
    conn = get_connection()
    try:
        for tpl in list_templates():
            if not tpl["active"]:
                continue
            if tpl["recur"] == "weekly" and tpl["weekday"] != weekday:
                continue
            exists = conn.execute(
                "SELECT 1 FROM log_entries WHERE source_template_id = ? AND date = ?",
                (tpl["id"], today),
            ).fetchone()
            if exists:
                continue
            add_log(
                tpl["title"],
                tpl["type"] or "todo",
                project=tpl["project"] or "",
                priority=tpl["priority"] or "normal",
                source_template_id=tpl["id"],
            )
            created += 1
        return created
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
