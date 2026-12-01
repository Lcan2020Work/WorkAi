"""只读 SQL 速查：迁移/联调时看数据用，禁止写操作（避免误改用户库）。

用法：python scripts/sqlq.py "SELECT id, title, status FROM tasks"
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

FORBIDDEN = ("insert", "update", "delete", "drop", "alter", "create", "attach", "pragma")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    sql = " ".join(sys.argv[1:]).strip().rstrip(";")
    if sql.split(None, 1)[0].lower() not in ("select", "with") or any(
        word in sql.lower() for word in FORBIDDEN
    ):
        print("仅允许 SELECT / WITH 查询")
        return 2

    conn = sqlite3.connect(get_settings().sqlite_abspath.as_uri() + "?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c))
                  for i, c in enumerate(cols)]
        print(" | ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
        print("-+-".join("-" * w for w in widths))
        for row in rows:
            print(" | ".join(str(v).ljust(w) for v, w in zip(row, widths)))
        print(f"\n({len(rows)} 行)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
