"""迁移自检闸门（2026-12 卡片降级事故后的防漂移用例）。

覆盖三态判定与三个出口：
- `app.db.migration_status.schema_status()`：未纳管 / 落后 / 一致 / 未知版本 /
  空版本表 / 多行；
- 全新空库自动纳管（is_fresh_db → adopt_fresh_schema，Docker 空卷首启形态）；
- `/api/v1/health/ready`：未就绪必 503，跑完 upgrade 立即恢复 200（实时核对）；
  `/health` 不受迁移状态影响（compose healthcheck 依赖此点）；
- lifespan 启动自检：落后 / 未纳管打 warning。

迁移编程接口与 test_migrations.py 同口径：`DATABASE_PATH` 由 db_file 指到
临时文件，绝不可能碰到 backend/data/worklog_data.db。
"""

import sqlite3
from pathlib import Path
from unittest import mock

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.db.migration_status import schema_status

BACKEND = Path(__file__).resolve().parents[1]
READY = "/api/v1/health/ready"
HEALTH = "/api/v1/health"


@pytest.fixture
def alembic_cfg(db_file):
    cfg = Config(str(BACKEND / "alembic.ini"))
    # script_location 相对 cwd；测试进程 cwd 不保证是 backend → 绝对化（同 test_migrations）
    cfg.set_main_option("script_location", str(BACKEND / "app" / "db" / "migrations"))
    return cfg


def _head_and_prev(cfg):
    """(head, head 的上一版)。动态获取：未来新增迁移时用例不碎。"""
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    prev = script.get_revision(head).down_revision
    assert isinstance(prev, str), f"head {head} 的 down_revision 不是单值：{prev!r}"
    return head, prev


# ---------------- schema_status 三态与异常分支 ----------------


def test_unmanaged_db_is_not_ready(db):
    """create_all 兜底的库（无 alembic_version 表）→ 未纳管、不就绪。"""
    status = schema_status()
    assert status["managed"] is False
    assert status["ok"] is False
    assert status["head"], "head 必须可读"
    assert "纳管" in status["detail"]


def test_behind_head_reports_gap(alembic_cfg, db_file):
    """库停在上一版本 → detail 精确给出「落后 1 个迁移」（沿 down_revision 计数）。"""
    head, prev = _head_and_prev(alembic_cfg)
    command.upgrade(alembic_cfg, prev)
    status = schema_status()
    assert status["managed"] is True
    assert status["ok"] is False
    assert status["current"] == prev
    assert status["head"] == head
    assert status["detail"] == f"落后 1 个迁移（{prev} → {head}）：执行 python -m alembic upgrade head"


def test_at_head_is_ready(alembic_cfg, db_file):
    command.upgrade(alembic_cfg, "head")
    status = schema_status()
    assert status["ok"] is True
    assert status["current"] == status["head"]


def test_unknown_revision_is_flagged(alembic_cfg, db_file):
    """alembic_version 指向本地链上不存在的版本（如来自更新的服务）→ 未就绪。"""
    command.upgrade(alembic_cfg, "head")
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = 'future_rev'")
        conn.commit()
    status = schema_status()
    assert status["ok"] is False
    assert "不在本地迁移链上" in status["detail"]


def test_empty_version_table_is_flagged(alembic_cfg, db_file):
    """版本表存在但为空 → 未就绪；提示只给 upgrade head（stamp 会假绿，不得出现）。"""
    command.upgrade(alembic_cfg, "head")
    with sqlite3.connect(db_file) as conn:
        conn.execute("DELETE FROM alembic_version")
        conn.commit()
    status = schema_status()
    assert status["managed"] is True
    assert status["ok"] is False
    assert status["current"] is None
    assert "为空" in status["detail"]
    assert "stamp" not in status["detail"], "空表提示不得推荐 stamp head（只写版本不补结构）"


def test_multi_row_version_is_flagged(alembic_cfg, db_file):
    """alembic_version 出现多行（多 head 分支）与单链预期不符 → 未就绪。"""
    command.upgrade(alembic_cfg, "head")
    with sqlite3.connect(db_file) as conn:
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('extra_branch')")
        conn.commit()
    status = schema_status()
    assert status["ok"] is False
    assert status["managed"] is True
    assert "多 head" in status["detail"]
    assert "extra_branch" in status["current"]


# ---------------- 全新空库自动纳管（Docker 空卷首启形态）----------------


def test_fresh_empty_db_is_auto_adopted(db_file):
    """全新空库：lifespan 建表后自动 stamp head，ready 直接 200（缺陷 1 的回归锁）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        resp = c.get(READY)
    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "ready"
    assert body["migrations"]["managed"] is True
    assert body["migrations"]["current"] == body["migrations"]["head"]

    # 重启幂等：第二次启动库已非全新（有表）→ 不重复 stamp，依旧就绪
    with TestClient(app) as c2:
        assert c2.get(READY).status_code == 200


def test_fresh_db_in_missing_parent_dir_is_adopted(db_file, monkeypatch):
    """DATABASE_PATH 指向尚不存在的多级目录：探测前自动建父目录，仍走自动纳管。

    db_file 提供基线环境与 teardown 重置；这里换成缺失的多级路径，复刻
    「自定义数据目录首启」——旧版探测抛错被吞，会静默退化成「有表无版本」
    的永久 503（评审实测复现过的漏洞）。
    """
    from app.core.config import get_settings

    nested = db_file.parent / "missing" / "deeper" / db_file.name
    monkeypatch.setenv("DATABASE_PATH", str(nested))
    get_settings.cache_clear()

    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        resp = c.get(READY)
    assert resp.status_code == 200
    assert resp.json()["migrations"]["managed"] is True
    assert nested.exists(), "库文件应在缺失目录下被建出"


# ---------------- 端点层：状态迁移与语义区分 ----------------


@pytest.fixture
def unmanaged_client(db):
    """有表但未纳管的库 + 完整 ASGI 栈（lifespan 不会自动 stamp）。

    先经 db fixture 建表，lifespan 的 is_fresh_db() 才会判为非全新、跳过
    自动纳管——用显式 fixture 依赖取代「参数顺序约定」，得到稳定的
    「历史漂移库」形态。
    """
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def test_readiness_follows_schema_state_and_health_stays_ok(unmanaged_client, alembic_cfg):
    """有表但未纳管：ready 503（/health 仍 200）；upgrade head 后免重启恢复 200。"""
    client = unmanaged_client
    resp = client.get(READY)
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["database"]["ok"] is True, "库本身可用，503 必须来自迁移状态"
    assert body["migrations"]["managed"] is False
    # compose healthcheck 走 /health：迁移状态不得影响存活语义
    assert client.get(HEALTH).status_code == 200

    command.upgrade(alembic_cfg, "head")

    resp = client.get(READY)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["migrations"]["ok"] is True


def test_readiness_reports_stub_when_db_down(client):
    """库不可用：跳过迁移自检，migrations 返回结构化 stub 而非抛异常。"""
    with mock.patch(
        "app.main.db_ready", return_value={"ok": False, "dialect": "sqlite", "error": "boom"}
    ):
        resp = client.get(READY)
    assert resp.status_code == 503
    body = resp.json()
    assert body["database"]["ok"] is False
    assert body["migrations"]["ok"] is False
    assert body["migrations"]["managed"] is None
    assert "数据库不可用" in body["migrations"]["detail"]


def test_readiness_unknown_revision_is_503(client, db_file):
    """未知版本在端点层同样 503（而非单测层通过、端点层漏判）。"""
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE alembic_version SET version_num = 'future_rev'")
        conn.commit()
    resp = client.get(READY)
    assert resp.status_code == 503
    assert "不在本地迁移链上" in resp.json()["migrations"]["detail"]


# ---------------- lifespan 启动自检告警 ----------------


def test_startup_logs_warning_when_behind(alembic_cfg):
    """落后时启动必打 warning（不挡启动），且 ready 报 503。"""
    _head, prev = _head_and_prev(alembic_cfg)
    command.upgrade(alembic_cfg, prev)

    from fastapi.testclient import TestClient

    from app.main import app

    # 不用 caplog：alembic 的 fileConfig 会替换 root handlers（caplog 的挂在
    # root 上被清掉），捕获不可靠；spy 模块 logger 的 warning 调用最稳。
    with mock.patch("app.db.migration_status.logger") as fake_logger:
        with TestClient(app) as c:
            resp = c.get(READY)

    fake_logger.warning.assert_called_once()
    template, detail = fake_logger.warning.call_args[0]
    assert "迁移自检未通过" in template
    assert "落后 1 个迁移" in detail
    assert resp.status_code == 503


def test_startup_logs_warning_when_unmanaged(db):
    """未纳管（有表但无版本表）同样打 warning——这是历史漂移库的常见形态。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with mock.patch("app.db.migration_status.logger") as fake_logger:
        with TestClient(app) as c:
            resp = c.get(READY)

    fake_logger.warning.assert_called_once()
    _template, detail = fake_logger.warning.call_args[0]
    assert "纳管" in detail
    assert resp.status_code == 503