"""DDL 速查：打印关键表的建表语句，用于核对 NOT NULL 列（迁移 raw INSERT 必须显式给值）。

用法：python scripts/ddl_dump.py [table ...]
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

DEFAULT_TABLES = (
    "users",
    "tasks",
    "projects",
    "task_subtasks",
    "tags",
    "task_tags",
    "time_entries",
    "change_log",
    "sync_conflicts",
)


def main() -> int:
    names = tuple(sys.argv[1:]) or DEFAULT_TABLES
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for name in names:
            if name not in existing:
                print(f"-- {name}: <缺失>")
                continue
            sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name = ?", (name,)
            ).fetchone()[0]
            print(sql + ";\n")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
