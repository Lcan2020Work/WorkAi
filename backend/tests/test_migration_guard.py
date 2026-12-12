"""迁移自检闸门（2026-12 卡片降级事故后的防漂移用例）。

覆盖三态判定与两个出口：
- `app.db.migration_status.schema_status()`：未纳管 / 落后 / 一致 / 未知版本；
- `/api/v1/health/ready`：未就绪必 503，跑完 upgrade 立即恢复 200（实时核对）；
- lifespan 启动自检：落后时打 warning（caplog 捕获）。

迁移编程接口与 test_migrations.py 同口径：`DATABASE_PATH` 由 db_file 指到
临时文件，绝不可能碰到 backend/data/worklog_data.db。
"""

import sqlite3
from pathlib import Path
from unittest import mock

import pytest
from alembic import command
from alembic.config import Config

from app.db.migration_status import schema_status

BACKEND = Path(__file__).resolve().parents[1]
# head 的上一版；未来再新增迁移时它依然处于「落后」态，断言不锁死步数
BEFORE_LAST = "0012_workflow_tasks_model"
READY = "/api/v1/health/ready"


@pytest.fixture
def alembic_cfg(db_file):
    cfg = Config(str(BACKEND / "alembic.ini"))
    # script_location 相对 cwd；测试进程 cwd 不保证是 backend → 绝对化（同 test_migrations）
    cfg.set_main_option("script_location", str(BACKEND / "app" / "db" / "migrations"))
    return cfg


def test_unmanaged_db_is_not_ready(db):
    """create_all 兜底的库（无 alembic_version 表）→ 未纳管、不就绪。"""
    status = schema_status()
    assert status["managed"] is False
    assert status["ok"] is False
    assert status["head"], "head 必须可读"
    assert "纳管" in status["detail"]


def test_behind_head_reports_gap(alembic_cfg, db_file):
    """库停在上一版本 → ok=False、managed=True、detail 指出落后。"""
    command.upgrade(alembic_cfg, BEFORE_LAST)
    status = schema_status()
    assert status["managed"] is True
    assert status["ok"] is False
    assert status["current"] == BEFORE_LAST
    assert status["current"] != status["head"]
    assert "落后" in status["detail"]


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


def test_readiness_endpoint_follows_schema_state(client, alembic_cfg):
    """就绪探针实时核对：未纳管 503 → upgrade head 后免重启恢复 200。"""
    resp = client.get(READY)
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["database"]["ok"] is True, "库本身可用，503 必须来自迁移状态"
    assert body["migrations"]["managed"] is False

    command.upgrade(alembic_cfg, "head")

    resp = client.get(READY)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["migrations"]["ok"] is True


def test_startup_logs_warning_when_behind(alembic_cfg, db_file):
    """lifespan 启动自检：落后必打 warning（不挡启动），且 ready 报 503。"""
    command.upgrade(alembic_cfg, BEFORE_LAST)

    from fastapi.testclient import TestClient

    from app.main import app

    # 不用 caplog：env.py 的 fileConfig 会清掉 root 上 pytest 挂的 handler，
    # 导致漏捕；直接 spy 模块 logger 的 warning 调用更稳。
    with mock.patch("app.db.migration_status.logger") as fake_logger:
        with TestClient(app) as c:
            resp = c.get(READY)

    fake_logger.warning.assert_called_once()
    template, detail = fake_logger.warning.call_args[0]
    assert "迁移自检未通过" in template
    assert "落后" in detail
    assert resp.status_code == 503