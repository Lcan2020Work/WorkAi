"""M5-E / TD-21 同步设备清单回归：sync_devices 此前只有表没有写入方。

三条不变量（PROD §5.5）：
1) 平台推断（electron/android/web）与 UA 摘要截断落库（模型列宽 80）；
2) GET /sync/state 带 X-Device-Id → upsert 行并把 device 回给本设备；不带 → device=null 不建行；
3) POST /sync/push 带 X-Device-Id → last_pushed_at/last_cursor 推进；登录登记失败只告警不阻断。
"""

import uuid

from sqlalchemy import func, select

from app.db.engine import session_scope
from app.db.models import SyncDevice
from app.shared.sync.device_repo import platform_from_ua, register_device

STATE = "/api/v1/sync/state"
PUSH = "/api/v1/sync/push"


def _push_op():
    return {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "create",
        "payload": {"title": "设备登记-push"},
    }


# ---------------- 平台推断 / 仓储 upsert ----------------


def test_platform_from_ua_infers_client_kind():
    assert platform_from_ua("WorkAi-Desktop/1.0 Electron/33.0.0") == "electron"
    assert platform_from_ua("Mozilla/5.0 (Linux; Android 14; Pixel 8) Chrome/120") == "android"
    assert platform_from_ua("Mozilla/5.0 (Windows NT 10.0; Win64; x64)") == "web"
    assert platform_from_ua(None) == "web"


def test_register_device_upserts_platform_and_truncates_ua(db):
    from app.core.deps import get_current_user_id

    uid = get_current_user_id()
    register_device("", uid, "Mozilla/5.0")  # 空 key：不建行
    register_device("   ", uid, "Mozilla/5.0")
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(SyncDevice)).scalar() == 0

    ua_android = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile"
    register_device("dev-android-1", uid, ua_android)
    with session_scope() as s:
        row = s.execute(select(SyncDevice).where(SyncDevice.device_key == "dev-android-1")).scalar_one()
        assert row.user_id == uid
        assert row.platform == "android"
        assert row.name == ua_android[:80]
        assert row.last_seen_at is not None
        first_seen = row.last_seen_at
        row_id = row.id

    long_ua = "A" * 100 + " Electron/33"
    register_device("dev-android-1", uid, long_ua)
    with session_scope() as s:
        row = s.execute(select(SyncDevice).where(SyncDevice.device_key == "dev-android-1")).scalar_one()
        assert row.id == row_id, "同 device_key 必须 upsert 而不是新建行"
        assert len(row.name) == 80, "UA 摘要必须按模型列宽截断"
        assert row.platform == "electron"
        assert row.last_seen_at >= first_seen


def test_register_device_never_breaks_login(monkeypatch, db, caplog):
    """设备清单是旁路观测：底层写库失败只能告警，不能把登录主流程拖崩。"""
    import app.db.uow as uow_mod
    from app.shared.sync import device_repo

    class BoomUnitOfWork:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            raise RuntimeError("db down")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(uow_mod, "UnitOfWork", BoomUnitOfWork)
    register_device("dev-boom", 1, "Mozilla/5.0")  # 不抛异常即通过
    assert any(r.name == device_repo.logger.name for r in caplog.records)


# ---------------- 同步接口：/sync/state 与 /sync/push 设备登记 ----------------


def test_sync_state_registers_and_returns_device(client):
    ua = "Mozilla/5.0 (Linux; Android 14) Chrome/120"
    resp = client.get(STATE, headers={"X-Device-Id": "tablet-001", "User-Agent": ua})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["min_cursor"] == 0
    device = data["device"]
    assert device is not None
    assert device["device_key"] == "tablet-001"
    assert device["platform"] == "android"
    assert device["last_cursor"] == data["server_cursor"] == 0
    assert device["last_pushed_at"] is None
    assert device["last_seen_at"]

    with session_scope() as s:
        row = s.execute(select(SyncDevice).where(SyncDevice.device_key == "tablet-001")).scalar_one()
        assert row.platform == "android"
        assert row.name == ua

    # 同设备换形态再访问：同一行刷新 platform，不新建
    again = client.get(
        STATE,
        headers={"X-Device-Id": "tablet-001", "User-Agent": "WorkAi-Desktop/1.0 Electron/33"},
    ).json()["data"]
    assert again["device"]["platform"] == "electron"
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(SyncDevice)).scalar() == 1


def test_sync_state_without_device_header_returns_null_and_creates_no_row(client):
    data = client.get(STATE).json()["data"]
    assert data["device"] is None
    with session_scope() as s:
        assert s.execute(select(func.count()).select_from(SyncDevice)).scalar() == 0


def test_sync_push_marks_device_pushed_and_advances_cursor(client):
    resp = client.post(
        PUSH,
        json={"ops": [_push_op()]},
        headers={"X-Device-Id": "pc-1", "User-Agent": "WorkAi-Desktop/1.0 Electron/33"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["applied"] == 1
    device = data["device"]
    assert device is not None
    assert device["device_key"] == "pc-1"
    assert device["platform"] == "electron"
    assert device["last_pushed_at"] is not None, "push 后必须记 last_pushed_at"
    assert device["last_cursor"] >= data["server_cursor"] > 0

    with session_scope() as s:
        row = s.execute(select(SyncDevice).where(SyncDevice.device_key == "pc-1")).scalar_one()
        assert row.last_pushed_at is not None
        assert int(row.last_cursor) >= data["server_cursor"]
