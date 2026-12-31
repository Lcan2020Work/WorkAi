"""M5-E 可观测性回归：请求 ID 白名单与串链、访问日志、慢请求告警。

三条不变量（PROD §5.5）：
1) 入站 X-Request-Id 合法沿用、非法/缺失回退服务端 32 hex；响应头、访问日志与业务日志同值；
2) 每请求一行 workai.access INFO（方法/路径/状态/耗时/request_id），
   且 workai.* 业务日志经 LogRecordFactory 自动带当前 request_id（反代日志 ↔ 业务日志串链）；
3) 超过读/写阈值发 workai.http WARNING；阈值 0 = 关闭。
"""

import logging
import re
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.observability import (
    REQUEST_ID_HEADER,
    _ID_RE,
    get_request_id,
    install_observability,
    sanitize_request_id,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32 = re.compile(r"^[0-9a-f]{32}$")


# ---------------- 白名单清洗（外部输入，防日志注入）----------------


def test_sanitize_request_id_whitelist():
    assert sanitize_request_id("abc-123_X.Y:z") == "abc-123_X.Y:z"
    assert sanitize_request_id("a" * 64) == "a" * 64
    assert sanitize_request_id("  pad-me  ") == "pad-me"
    assert sanitize_request_id(None) is None
    assert sanitize_request_id("") is None
    assert sanitize_request_id("a" * 65) is None, "超长必须拒绝"
    assert sanitize_request_id("bad id") is None, "含空格必须拒绝"
    assert sanitize_request_id("evil\nX-Injected: 1") is None, "换行注入必须拒绝"
    assert sanitize_request_id('x"; rm -rf') is None


def test_nginx_request_id_map_matches_backend_whitelist():
    """两侧口径必须同源：nginx map 正则与后端 _ID_RE 共享同一字符类与长度上限。"""
    nginx = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert f'~{_ID_RE.pattern}" $http_x_request_id;' in nginx


# ---------------- 请求 ID 透传 / 回写 / 日志串链 ----------------


def test_request_id_outside_request_is_dash():
    assert get_request_id() == "-"


def test_access_log_and_response_header_share_generated_request_id(client, caplog):
    caplog.set_level(logging.INFO, logger="workai.access")
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    rid = resp.headers.get(REQUEST_ID_HEADER)
    assert rid and HEX32.match(rid), f"缺失/非法回退 32 hex：{rid!r}"

    matched = [
        r for r in caplog.records if r.name == "workai.access" and getattr(r, "request_id", None) == rid
    ]
    assert matched, f"响应头 ID {rid} 在访问日志里找不到同值记录"
    msg = matched[-1].getMessage()
    assert "method=GET" in msg and "path=/api/v1/health" in msg and "status=200" in msg
    assert "duration_ms=" in msg and f"request_id={rid}" in msg


def test_valid_inbound_request_id_is_reused_and_echoed(client):
    resp = client.get("/api/v1/health", headers={REQUEST_ID_HEADER: "web-20261231.01:abc"})
    assert resp.status_code == 200
    assert resp.headers.get(REQUEST_ID_HEADER) == "web-20261231.01:abc"


def test_invalid_inbound_request_id_is_replaced_with_generated(client):
    resp = client.get("/api/v1/health", headers={REQUEST_ID_HEADER: "bad id;inject"})
    rid = resp.headers.get(REQUEST_ID_HEADER)
    assert rid and HEX32.match(rid), "非法入站 ID 必须被丢弃并回退生成"


def test_error_responses_still_carry_request_id_and_access_log(client, caplog):
    """404/500 也要能按响应头回查日志（中间件包住整个 ASGI 调用）。"""
    caplog.set_level(logging.INFO, logger="workai.access")
    resp = client.get("/api/v1/definitely-not-exist")
    assert resp.status_code == 404
    rid = resp.headers.get(REQUEST_ID_HEADER)
    assert rid and HEX32.match(rid)
    assert any(
        r.name == "workai.access" and getattr(r, "request_id", None) == rid and "status=404" in r.getMessage()
        for r in caplog.records
    )


def test_business_log_and_endpoint_carry_current_request_id(caplog):
    caplog.set_level(logging.INFO)
    app = FastAPI()
    install_observability(app)
    biz = logging.getLogger("workai.business")

    @app.get("/probe")
    def probe() -> dict:
        biz.info("业务探针日志")
        return {"request_id": get_request_id()}

    with TestClient(app) as c:
        resp = c.get("/probe", headers={REQUEST_ID_HEADER: "trace-abc.1:2"})

    assert resp.headers.get(REQUEST_ID_HEADER) == "trace-abc.1:2"
    assert resp.json()["request_id"] == "trace-abc.1:2", "同步 endpoint 线程里必须读到请求上下文"
    records = [r for r in caplog.records if r.name == "workai.business"]
    assert records and records[-1].request_id == "trace-abc.1:2", "业务日志未自动携带 request_id"


# ---------------- 慢请求告警 ----------------


def test_slow_requests_warn_with_threshold_and_skip_fast(caplog):
    from app.core.config import Settings

    app = FastAPI()
    install_observability(app, Settings(slow_request_read_ms=80, slow_request_write_ms=80))

    @app.get("/fast")
    def fast() -> dict:
        return {"ok": True}

    @app.get("/slow-read")
    def slow_read() -> dict:
        time.sleep(0.18)
        return {"ok": True}

    @app.post("/slow-write")
    def slow_write() -> dict:
        time.sleep(0.18)
        return {"ok": True}

    caplog.set_level(logging.WARNING, logger="workai.http")
    with TestClient(app) as c:
        assert c.get("/fast").status_code == 200
        assert c.get("/slow-read").status_code == 200
        assert c.post("/slow-write").status_code == 200

    warnings = [r.getMessage() for r in caplog.records if r.name == "workai.http"]
    assert not any("path=/fast" in m for m in warnings), "快请求不应告警"
    read_logs = [m for m in warnings if "method=GET path=/slow-read" in m]
    write_logs = [m for m in warnings if "method=POST path=/slow-write" in m]
    assert read_logs and "threshold_ms=80" in read_logs[0] and "request_id=" in read_logs[0]
    assert write_logs and "threshold_ms=80" in write_logs[0]


def test_slow_warning_disabled_when_threshold_zero(caplog):
    from app.core.config import Settings

    app = FastAPI()
    install_observability(app, Settings(slow_request_read_ms=0, slow_request_write_ms=0))

    @app.get("/sleepy")
    def sleepy() -> dict:
        time.sleep(0.02)
        return {"ok": True}

    caplog.set_level(logging.WARNING, logger="workai.http")
    with TestClient(app) as c:
        assert c.get("/sleepy").status_code == 200
    assert not [r for r in caplog.records if r.name == "workai.http"], "阈值 0 应关闭告警"
