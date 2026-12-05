"""只读 SQL 速查：迁移/联调时看数据用，禁止写操作（避免误改用户库）。

用法：python scripts/sqlq.py "SELECT id, title, status FROM tasks"
"""

import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

# 语汇要按**词边界**匹配，不能拿子串判。旧写法用 `word in sql` 的子串包集，
# 结果是 `created_at` / `updated_at` / `deleted_at` 全部误判为写操作——而这三列
# 本仓每表都有，等于这个速查工具从来查不了带时间戳的行。
# 真正的防线是下面的 `?mode=ro` 只读连接 + sqlite 驱动不接受多语句；
# 这里只作为第二道闸保留。
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|vacuum|reindex)\b", re.I)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    sql = " ".join(sys.argv[1:]).strip().rstrip(";")
    if sql.split(None, 1)[0].lower() not in ("select", "with") or FORBIDDEN.search(sql):
        print("仅允许 SELECT / WITH 查询（写操作关键字被拦；若确认是列名误伤，请改本脚本的正则）")
        return 2

    conn = sqlite3.connect(get_settings().sqlite_abspath.as_uri() + "?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        widths = [
            max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(str(c))
            for i, c in enumerate(cols)
        ]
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
