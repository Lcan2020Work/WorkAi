"""data bridge: 旧 log_entries → projects / tasks / task_subtasks / time_entries

Revision ID: 0002_data_bridge
Revises: 0001_baseline
Create Date: 2026-11-30

原则：
  1. 只复制不删除，旧表原样保留（随时可 downgrade 回滚）；
  2. 幂等：tasks.client_uuid 记 'legacy:<旧id>'，重复执行不会二次插入；
  3. 迁移后补写 change_log，保证多设备增量拉取能拿到历史数据；
  4. 离线 --sql 下整段跳过：纯数据桥接无 DDL，读行逻辑无法在 MockConnection
     上渲染；干净库在线行为本即早退（log_entries 不存在），跳过与之一致。
"""

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import context, op

revision = "0002_data_bridge"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

STATUS_MAP = {
    "done": "done",
    "doing": "doing",
    "todo": "todo",
    "blocked": "blocked",
    "note": "note",
}


def _parse_dt(value):
    if not value:
        return None
    text = str(value)[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_tags(raw):
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        name = str(item).strip()[:40]
        if name and name not in out:
            out.append(name)
    return out[:12]


def _ensure_local_user(bind, now):
    user_id = bind.execute(sa.text("SELECT id FROM users WHERE username = 'local'")).scalar()
    if user_id:
        return int(user_id)
    result = bind.execute(
        sa.text(
            "INSERT INTO users (username, display_name, role, is_active, is_virtual, created_at, updated_at)"
            " VALUES ('local', '本机用户', 'super_admin', 1, 1, :c, :u)"
        ),
        {"c": now, "u": now},
    )
    return int(result.lastrowid)


def upgrade() -> None:
    if context.is_offline_mode():
        # 读行 + 逐行 INSERT 无法在 MockConnection 上渲染——Alembic 注入的 execute
        # 不返回结果集（.mappings()/.scalar()/.lastrowid 全不可用），守卫放行也只会
        # 死在下一行。口径同 0012/0013：读行数据段整段跳过；静态 DML 的 0004 照常
        # 渲染（0005 只出非 no-op 分支——配置时区偏移为 0 时 _shift() 短路，在线同此）；
        # 本迁移无 DDL。
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("log_entries"):
        return  # 干净库：只建表，无历史数据可搬

    now = datetime.utcnow()
    owner_id = _ensure_local_user(bind, now)
    legacy_rows = bind.execute(sa.text("SELECT * FROM log_entries ORDER BY id")).mappings().all()

    # 1) 旧 project 字符串 → projects 表（按名去重，重跑不产生重复项目）
    project_ids = {}
    for (name,) in bind.execute(
        sa.text(
            "SELECT DISTINCT project FROM log_entries"
            " WHERE project IS NOT NULL AND TRIM(project) <> '' ORDER BY project"
        )
    ):
        clean = str(name).strip()[:120]
        existed = bind.execute(
            sa.text("SELECT id FROM projects WHERE name = :n AND owner_id = :o"),
            {"n": clean, "o": owner_id},
        ).scalar()
        if existed:
            project_ids[clean] = int(existed)
            continue
        result = bind.execute(
            sa.text(
                "INSERT INTO projects (name, status, owner_id, created_at, updated_at, version)"
                " VALUES (:n, 'active', :o, :c, :u, 1)"
            ),
            {"n": clean, "o": owner_id, "c": now, "u": now},
        )
        project_ids[clean] = int(result.lastrowid)

    for row in legacy_rows:
        client_uuid = f"legacy:{row['id']}"
        if bind.execute(sa.text("SELECT 1 FROM tasks WHERE client_uuid = :u"), {"u": client_uuid}).scalar():
            continue  # 幂等

        started = _parse_dt(row.get("start_time"))
        ended = _parse_dt(row.get("end_time"))
        status = STATUS_MAP.get(row.get("type"), "todo")
        created = _parse_dt(row.get("created_at")) or now
        result = bind.execute(
            sa.text(
                "INSERT INTO tasks (title, detail, status, priority, work_date, due_date, project_id,"
                " source, source_ref, link, plan_min, spent_min, started_at, ended_at, completed_at,"
                " is_key, sort_order, owner_id, created_at, updated_at, version, client_uuid)"
                " VALUES (:title, :detail, :status, :priority, :work_date, :due_date, :project_id,"
                " :source, :source_ref, :link, :plan_min, :spent_min, :started_at, :ended_at, :completed_at,"
                " :is_key, :sort_order, :owner_id, :created_at, :updated_at, 1, :client_uuid)"
            ),
            {
                "title": (str(row["title"] or "").strip() or "（旧记录无标题）")[:300],
                "detail": row.get("detail"),
                "status": status,
                "priority": row.get("priority") or "normal",
                "work_date": str(row["date"] or now.date())[:10],
                "due_date": row.get("due_date") or None,
                "project_id": project_ids.get(str(row.get("project") or "").strip()),
                "source": "template" if row.get("source_template_id") else "manual",
                "source_ref": str(row["source_template_id"]) if row.get("source_template_id") else None,
                "link": row.get("link"),
                "plan_min": 0,
                "spent_min": int(row.get("duration_min") or 0),
                "started_at": started,
                "ended_at": ended,
                "completed_at": ended if status == "done" else None,
                "is_key": 0,
                "sort_order": int(row["id"]),
                "owner_id": owner_id,
                "created_at": created,
                "updated_at": now,
                "client_uuid": client_uuid,
            },
        )
        task_id = int(result.lastrowid)

        # 2) 标签：旧 JSON 数组 → tags / task_tags
        for tag_name in _parse_tags(row.get("tags")):
            tag_id = bind.execute(
                sa.text("SELECT id FROM tags WHERE name = :n AND owner_id = :o"),
                {"n": tag_name, "o": owner_id},
            ).scalar()
            if tag_id is None:
                created_tag = bind.execute(
                    sa.text(
                        "INSERT INTO tags (name, owner_id, created_at, updated_at) VALUES (:n, :o, :c, :u)"
                    ),
                    {"n": tag_name, "o": owner_id, "c": now, "u": now},
                )
                tag_id = int(created_tag.lastrowid)
            bind.execute(
                sa.text("INSERT OR IGNORE INTO task_tags (task_id, tag_id) VALUES (:t, :g)"),
                {"t": task_id, "g": tag_id},
            )

        # 3) 子任务：旧 subtasks(log_id) → task_subtasks(task_id)
        if sa.inspect(bind).has_table("subtasks"):
            for sub in bind.execute(
                sa.text("SELECT * FROM subtasks WHERE log_id = :l ORDER BY id"), {"l": row["id"]}
            ).mappings():
                bind.execute(
                    sa.text(
                        "INSERT INTO task_subtasks (task_id, title, done, sort_order,"
                        " owner_id, created_at, updated_at, version)"
                        " VALUES (:t, :ti, :d, :so, :o, :c, :u, 1)"
                    ),
                    {
                        "t": task_id,
                        "ti": sub["title"],
                        "d": 1 if sub["done"] else 0,
                        "so": int(sub["id"]),
                        "o": owner_id,
                        "c": _parse_dt(sub.get("created_at")) or now,
                        "u": now,
                    },
                )

        # 4) 工时明细（让 time_entries 从一开始就有数据，供专注趋势分析）
        if (row.get("duration_min") or 0) > 0:
            bind.execute(
                sa.text(
                    "INSERT INTO time_entries (task_id, kind, minutes, day, owner_id, created_at, updated_at, version)"
                    " VALUES (:t, 'manual', :m, :d, :o, :c, :u, 1)"
                ),
                {
                    "t": task_id,
                    "m": float(row["duration_min"]),
                    "d": str(row["date"] or now.date())[:10],
                    "o": owner_id,
                    "c": now,
                    "u": now,
                },
            )

        # 5) 变更流补记
        bind.execute(
            sa.text(
                "INSERT INTO change_log (entity_type, entity_id, op, owner_id, actor_id,"
                " patch, version_after, ts)"
                " VALUES ('task', :entity_id, 'create', :o, :o, :patch, 1, :ts)"
            ),
            {
                "entity_id": str(task_id),
                "o": owner_id,
                "patch": json.dumps({"title": row["title"], "status": status}, ensure_ascii=False),
                "ts": now,
            },
        )


def downgrade() -> None:
    if context.is_offline_mode():
        # 全为依赖 has_table 守卫的数据删除（守卫无法离线求值），整段跳过；
        # 与 upgrade 对称：离线只渲染可静态求值的内容，读行数据段跳过。
        return
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("tasks"):
        return
    bind.execute(
        sa.text(
            "DELETE FROM task_tags WHERE task_id IN (SELECT id FROM tasks WHERE client_uuid LIKE 'legacy:%')"
        )
    )
    bind.execute(
        sa.text(
            "DELETE FROM time_entries WHERE task_id IN (SELECT id FROM tasks WHERE client_uuid LIKE 'legacy:%')"
        )
    )
    bind.execute(
        sa.text(
            "DELETE FROM task_subtasks WHERE task_id IN (SELECT id FROM tasks WHERE client_uuid LIKE 'legacy:%')"
        )
    )
    bind.execute(
        sa.text(
            "DELETE FROM change_log WHERE entity_type = 'task' AND entity_id IN"
            " (SELECT CAST(id AS TEXT) FROM tasks WHERE client_uuid LIKE 'legacy:%')"
        )
    )
    bind.execute(sa.text("DELETE FROM tasks WHERE client_uuid LIKE 'legacy:%'"))
    # 旧表只在库里存在时才碰：log_entries 由 repository.init_db() 建，不在 SQLAlchemy 模型里
    # （env.py 已屏蔽），空库跑 `downgrade base` 时这句会直接 no such table: log_entries。
    # 实测踩过：标着 ✅ 的 M0 红线用例 5（downgrade base → upgrade head 可反复执行）
    # 在空库上根本跑不通——之前只在带旧表的生产库上验过，正好遮住了这个分支。
    if sa.inspect(bind).has_table("log_entries"):
        bind.execute(
            sa.text(
                "DELETE FROM projects WHERE name IN"
                " (SELECT DISTINCT project FROM log_entries WHERE TRIM(project) <> '')"
            )
        )
