"""SQLAlchemy 引擎与会话工厂。

设计要点：
- 单 Engine 复用（修复旧实现「每次调用新建 sqlite3 连接」，见技术债 D4）
- SQLite 强制 WAL / foreign_keys / busy_timeout：崩溃后数据完整、并发可读
- SQLite ↔ PostgreSQL 双兼容：模型不使用任一数据库的私有语法
"""

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.models.base import json_dumps

_engine: Engine | None = None
_session_factory: sessionmaker | None = None


def _apply_sqlite_pragmas(dbapi_conn, _record) -> None:
    settings = get_settings()
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute(f"PRAGMA busy_timeout={settings.sqlite_busy_timeout_ms}")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute(f"PRAGMA cache_size=-{settings.sqlite_cache_size_kb}")
    cursor.close()


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        settings = get_settings()
        url = settings.sqlalchemy_url
        kwargs = {
            "pool_pre_ping": True,
            "echo": settings.db_echo,
            "future": True,
            # SQLAlchemy 2.0 把 JSON 序列化器从类型构造参数改为引擎级注入：
            # 一处配置，所有 JSON 列（change_log.patch / sync_conflicts.*_snapshot / ext）自动生效
            "json_serializer": json_dumps,
        }
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 5}
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(_engine, "connect", _apply_sqlite_pragmas)
    return _engine


def get_session_factory() -> sessionmaker:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


def dispose_engine() -> None:
    """断开连接池并清空引擎单例（M4b-D 恢复应用专用）。

    恢复流程要替换库文件，必须先让池内连接全部断开（Windows 上文件被占用就无法替换）；
    下一次 get_engine() 会按同一路径重建——文件已被换成备份内容，天然读到新库。
    """
    global _engine, _session_factory
    stale = _engine
    _engine = None
    _session_factory = None
    if stale is not None:
        stale.dispose()


def new_session() -> Session:
    return get_session_factory()()


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务边界：正常提交、异常回滚。一个用例 = 一个事务（修复 D3）。"""
    session = new_session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_models() -> None:
    """开发期建表兜底（checkfirst，已存在即 no-op）；生产请走 alembic upgrade head。"""
    settings = get_settings()
    settings.sqlite_abspath.parent.mkdir(parents=True, exist_ok=True)
    if settings.db_auto_create:
        from app.db.models import Base

        Base.metadata.create_all(bind=get_engine(), checkfirst=True)
        _ensure_search_index()


SEARCH_INDEX_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5("
    " entity UNINDEXED, entity_id UNINDEXED, owner_id UNINDEXED,"
    " title, body, tokenize = 'unicode61'"
    ")"
)


def _ensure_search_index() -> None:
    """FTS5 派生表不在 SQLAlchemy metadata（0007 以 raw SQL 建），此处补建兜底。

    测试库与开发库走 `init_models()` 而非 alembic——不补这一句，索引钩子
    会在「no such table: search_index」上炸掉所有写用例。
    """
    engine = get_engine()
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        conn.execute(text(SEARCH_INDEX_DDL))


def db_ready() -> dict:
    """就绪探针：真实连一次库，避免「进程活着但库不可写」的假健康。"""
    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            journal = (
                conn.execute(text("PRAGMA journal_mode")).scalar()
                if engine.dialect.name == "sqlite"
                else None
            )
        return {"ok": True, "dialect": engine.dialect.name, "journal_mode": journal}
    except Exception as exc:  # pragma: no cover - 诊断路径
        return {"ok": False, "dialect": engine.dialect.name, "error": str(exc)}
