"""连接管理。

新代码一律使用 app.db.engine（SQLAlchemy）与 app.db.uow（事务边界）。

本模块保留 sqlite3 风格的 get_connection()，仅为了让旧 repository 在 M0 过渡期内
不断线（M1 删除 /logs 路由时一并移除），并做两件必要的修正：
  1. 与 SQLAlchemy 指向同一个数据库文件（修复 cwd 不同导致「两个库」的隐患）；
  2. 每条旧连接同样开启 WAL / foreign_keys / busy_timeout（旧实现完全没开）。
"""

import sqlite3

from app.core.config import get_settings
from app.db.engine import db_ready, get_engine, init_models, new_session, session_scope  # noqa: F401

__all__ = [
    "get_connection",
    "get_engine",
    "new_session",
    "session_scope",
    "init_models",
    "db_ready",
]


def get_connection() -> sqlite3.Connection:
    settings = get_settings()
    db_path = settings.sqlite_abspath
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if not settings.is_sqlite:
        raise RuntimeError(
            "DATABASE_URL 已指向非 SQLite 后端，旧 repository 不再可用；"
            "请改用 app.db.engine / app.db.uow（旧 /logs 接口将在 M1 移除）。"
        )

    conn = sqlite3.connect(db_path, timeout=settings.sqlite_busy_timeout_ms / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={settings.sqlite_busy_timeout_ms}")
    return conn
