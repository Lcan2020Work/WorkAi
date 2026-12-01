"""数据库体检：表清单 + 关键行数 + WAL/完整性。

用法：python scripts/check_db.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlite3  # noqa: E402

from app.core.config import get_settings  # noqa: E402

COUNTERS = (
    ("旧 log_entries", "log_entries"),
    ("旧 subtasks", "subtasks"),
    ("新 tasks", "tasks"),
    ("新 task_subtasks", "task_subtasks"),
    ("新 projects", "projects"),
    ("新 tags", "tags"),
    ("新 time_entries", "time_entries"),
    ("change_log", "change_log"),
    ("sync_conflicts", "sync_conflicts"),
    ("users", "users"),
)


def main() -> int:
    settings = get_settings()
    path = settings.sqlite_abspath
    if not path.exists():
        print(f"数据库不存在：{path}")
        return 1

    print(f"库文件：{path}  ({path.stat().st_size} bytes)")
    conn = sqlite3.connect(path)
    try:
        print("journal_mode =", conn.execute("PRAGMA journal_mode").fetchone()[0])
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        print(f"\n表数量：{len(existing)}")
        for label, table in COUNTERS:
            if table not in existing:
                print(f"  {label:<20} <缺失>")
                continue
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {label:<20} {count}")
        quick = conn.execute("PRAGMA quick_check").fetchone()[0]
        print("\nquick_check =", quick)
        return 0 if quick == "ok" else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
