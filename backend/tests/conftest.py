"""测试基座：**任何情况下都不允许碰生产库** `backend/data/worklog_data.db`。

为什么这个文件比测试本身重要：
本机 `backend/data/worklog_data.db` 是**真实工作数据**（现有的 `scripts/smoke_api.py`
就是直接写在它上面的，靠前缀 + 事后清理自证）。pytest 一旦误连同一个文件，
并发/异常/半途中断都可能污染用户真实记录，而这类事故**没有回滚点**。
所以这里的策略是「默认就指向临时目录」，而不是「记得传 fixture」。

三道闸：
  1. conftest **导入时**（早于任何测试模块 import app）就把 `DATABASE_PATH` 顶到
     一个会话级临时目录 → 忘记用 fixture 也写不到真库；
  2. 每个用例再换成独立文件，用例之间互不可见，也不必担心清理顺序；
  3. `_assert_not_production_db()` 在拿到设置后硬校验一次，命中生产路径直接 fail，
     而不是静默地往真库里写。

需要重置的进程态一共四处（少重置一个就会出现「上一个用例的数据还在」的假绿）：
  - `app.db.engine._engine` / `_session_factory`（模块级单例，绑着旧文件的连接池）
  - `app.core.config.get_settings`（`@lru_cache`）
  - `app.core.deps` 的身份上下文（ContextVar；`_local_user_id` 的 lru_cache 已按 TD-11 移除）
  - `app.services.template_runner._last_materialized`（TD-28 的当日桩，不清会让下一个
    用例的启动钩子直接跳过物化，看着像「功能坏了」其实是测试脏了）
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (BACKEND_ROOT / "data" / "worklog_data.db").resolve()

# ── 闸门 1：conftest 导入时就劫持默认库路径（pytest 保证 conftest 先于测试模块被导入）──
_SESSION_TMP = Path(tempfile.mkdtemp(prefix="workai-pytest-"))
atexit.register(shutil.rmtree, _SESSION_TMP, ignore_errors=True)
os.environ["DATABASE_PATH"] = str(_SESSION_TMP / "default.db")
os.environ.pop("DATABASE_URL", None)  # 显式 URL 优先级更高，留着会让测试连到真实后端


def _reset_process_state() -> None:
    """清掉所有绑库的进程级缓存（见模块 docstring 的四处清单）。"""
    from app.core import config as config_mod
    from app.core import deps as deps_mod
    from app.db import engine as engine_mod
    from app.services import template_runner

    stale_engine = engine_mod._engine
    engine_mod._engine = None
    engine_mod._session_factory = None
    if stale_engine is not None:
        stale_engine.dispose()  # 不 dispose 会留着旧文件的连接（Windows 上文件删不掉）
    config_mod.get_settings.cache_clear()
    deps_mod.clear_current_user()  # M4a：身份上下文；TD-11 后不再有 lru_cache 可清
    template_runner.reset_state()


def _assert_not_production_db() -> Path:
    from app.core.config import get_settings

    settings = get_settings()
    path = Path(settings.sqlite_abspath)
    if settings.database_url and not settings.database_url.startswith("sqlite"):
        raise RuntimeError(f"测试禁止连接非 SQLite 后端：{settings.database_url}")
    if path.resolve() == PRODUCTION_DB:
        raise RuntimeError(f"测试即将写入生产库，已拦截：{path}")
    return path


@pytest.fixture
def db_file(tmp_path, monkeypatch):
    """一个用例 = 一个全新的空库文件。"""
    path = tmp_path / "workai_test.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _reset_process_state()
    resolved = _assert_not_production_db()
    assert resolved == path, f"DATABASE_PATH 未生效，实际指向 {resolved}"
    yield path
    _reset_process_state()


@pytest.fixture
def db(db_file):
    """建好全套表结构（旧 legacy 表 + SQLAlchemy 新表）的库，供 service 层单测直接用。

    刻意**不走 alembic**：迁移链本身由 M0 红线用例 5（downgrade base → upgrade head）
    和 smoke 覆盖；单测要的是「每个用例 30ms 拿到一张白纸」，不是每次都跑迁移。
    legacy 表不在 SQLAlchemy 模型里（env.py 已屏蔽），所以必须由 repository 自己建。
    """
    from app.db import repository as repo
    from app.db.engine import init_models

    repo.init_db()
    init_models()
    return db_file


@pytest.fixture
def client(db_file):
    """跑完整 ASGI 栈的 TestClient（含 lifespan：建表 + 模板物化都会执行）。

    用 `with TestClient(app)` 而不是 `TestClient(app)`：lifespan 里挂着
    `init_db()` / `init_models()` / 模板物化，不进上下文管理器就不跑。

    注意：全新空库（本 fixture 的常态）会在 lifespan 里自动 stamp head 纳管
    （2026-12 迁移自检的配套行为，见 app/db/migration_status.py）；需要
    「有表但未纳管」形态的用例请先用 `db` fixture 建表再启 TestClient
    （参考 tests/test_migration_guard.py 的 unmanaged_client）。
    """
    from fastapi.testclient import TestClient

    from app.main import app

    _assert_not_production_db()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def owner_id(db):
    """当前归属用户 id（M0/M1 是虚拟用户 `local`，与线上口径一致）。"""
    from app.core.deps import get_current_user_id

    return get_current_user_id()


@pytest.fixture
def auth_env(monkeypatch, db_file):
    """切到真实登录形态（M4a）：test_auth / test_permissions 共用。

    依赖 db_file 保证开关在应用读配置之前落位；teardown 再清一次缓存，
    让 monkeypatch 恢复的环境变量（AUTH_ENABLED 默认 false）对下一个用例生效。
    """
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("JWT_SECRET", "test-secret-for-auth-tests")

    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def backup_env(db_file, monkeypatch, tmp_path):
    """备份目录隔离（M4b-D）：与生产库同纪律，测试绝不写 backend/data/backups。

    返回隔离后的备份目录 Path，供用例直接断言文件/清单存在性。
    """
    target = tmp_path / "backups"
    monkeypatch.setenv("BACKUP_DIR", str(target))

    from app.core.config import get_settings

    get_settings.cache_clear()
    yield target
    get_settings.cache_clear()
