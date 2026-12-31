"""M5-B 反代与安全收敛回归：CORS 同源 / 代理头信任链（TD-39）/ 部署配置不变量。

为什么静态断言也进 pytest：本机与 CI 没有 Docker/nginx/Caddy，`compose.prod.yml`、
`nginx.conf`、`Caddyfile` 的回归只能靠「配置即代码」守卫；能跑真 ASGI 的部分
（uvicorn ProxyHeadersMiddleware、CORS 中间件、app.serve 入口）一律跑真中间件
而不是字符串猜测。
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]

COMPOSE = yaml.safe_load((REPO_ROOT / "compose.prod.yml").read_text(encoding="utf-8"))
NGINX = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
NGINX_HEADERS = (REPO_ROOT / "frontend" / "nginx-security-headers.conf").read_text(encoding="utf-8")
NGINX_API = (REPO_ROOT / "frontend" / "nginx-api-proxy.conf").read_text(encoding="utf-8")
CADDYFILE = (REPO_ROOT / "deploy" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
# 生产信任链：compose 固定子网（nginx peer）+ 宿主回环跳（Caddy → 127.0.0.1:8080 后
# nginx 用 $proxy_add_x_forwarded_for 追加的 $remote_addr）
PROD_TRUSTED = "172.28.0.0/24,127.0.0.1"


# ---------- TD-39：X-Forwarded-For 信任链（uvicorn 真中间件）----------


def _echo_client(peer_ip: str, trusted: str = PROD_TRUSTED) -> TestClient:
    """把 /ip 回显挂上 uvicorn 的 ProxyHeadersMiddleware（与生产同一实现）。"""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    app = FastAPI()

    @app.get("/ip")
    def ip(request: Request) -> dict:
        return {"ip": request.client.host, "scheme": request.url.scheme}

    return TestClient(ProxyHeadersMiddleware(app, trusted_hosts=trusted), client=(peer_ip, 50000))


def test_proxy_chain_resolves_real_client_ip_behind_caddy_and_nginx():
    """浏览器(203.0.113.9) → Caddy → nginx 追加回环/网关跳 → backend（peer 在固定子网）。"""
    with _echo_client("172.28.0.5") as client:
        resp = client.get(
            "/ip",
            headers={"X-Forwarded-For": "203.0.113.9, 172.28.0.1", "X-Forwarded-Proto": "https"},
        )
    assert resp.json() == {"ip": "203.0.113.9", "scheme": "https"}


def test_proxy_chain_ignores_spoofed_xff_from_untrusted_peer():
    """不可信来源直连 backend（没经过 nginx）伪造 XFF 必须被忽略（防绕过当日去重）。"""
    with _echo_client("198.51.100.77") as client:
        resp = client.get(
            "/ip",
            headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"},
        )
    assert resp.json() == {"ip": "198.51.100.77", "scheme": "http"}


def test_serve_entry_feeds_trusted_proxy_ips_into_uvicorn():
    """单源回归：容器入口必须把 Settings.trusted_proxy_ips 传给 uvicorn（不是裸 CLI 默认）。"""
    from app import serve
    from app.core.config import get_settings

    captured: dict = {}
    original_run = serve.uvicorn.run
    old_env = os.environ.get("TRUSTED_PROXY_IPS")
    serve.uvicorn.run = lambda *a, **kw: captured.update({"args": a, **kw})  # type: ignore[assignment]
    os.environ["TRUSTED_PROXY_IPS"] = PROD_TRUSTED
    get_settings.cache_clear()
    try:
        serve.main()
    finally:
        serve.uvicorn.run = original_run  # type: ignore[assignment]
        if old_env is None:
            os.environ.pop("TRUSTED_PROXY_IPS", None)
        else:
            os.environ["TRUSTED_PROXY_IPS"] = old_env
        get_settings.cache_clear()
    assert captured["proxy_headers"] is True
    assert captured["forwarded_allow_ips"] == PROD_TRUSTED
    assert captured["args"] == ("app.main:app",)
    # M5-E：访问日志以 workai.access / nginx JSON 为准，关掉 uvicorn 自带重复访问行
    assert captured["access_log"] is False


# ---------- CORS 同源收敛（M5-B / SECURITY §六.4）----------


def _cors_client(cfg) -> TestClient:
    from app.main import install_cors

    app = FastAPI()
    install_cors(app, cfg)

    @app.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    return TestClient(app)


def test_cors_same_origin_mode_rejects_cross_origin():
    """线上同源：CORS_ORIGINS=[] + CORS_ORIGIN_REGEX= → 简单请求无 ACAO、预检 400。"""
    from app.core.config import Settings

    prod = Settings(cors_origins=[], cors_origin_regex="")
    with _cors_client(prod) as client:
        simple = client.get("/ping", headers={"Origin": "https://evil.example"})
        assert simple.status_code == 200
        # 关键断言：无 Allow-Origin（浏览器同源策略因此阻断跨源读取）；
        # Starlette 仍会无条件附 Allow-Credentials: true，单独存在不构成放行
        assert simple.headers.get("access-control-allow-origin") is None
        assert simple.headers.get("access-control-allow-methods") is None
        preflight = client.options(
            "/ping",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 400, "跨源预检必须被拒（不产生任何 Allow-*）"
        assert preflight.headers.get("access-control-allow-origin") is None


def test_cors_regex_still_applies_when_configured():
    """开发形态默认正则仍放行 localhost（收紧只影响线上空配置）。"""
    from app.core.config import Settings

    dev = Settings(
        cors_origins=["http://localhost:5173"],
        cors_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    )
    with _cors_client(dev) as client:
        resp = client.get("/ping", headers={"Origin": "http://localhost:5173"})
        assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
        denied = client.get("/ping", headers={"Origin": "https://evil.example"})
        assert denied.headers.get("access-control-allow-origin") is None


# ---------- 部署配置不变量（compose / nginx / Caddy / Dockerfile）----------


def test_compose_prod_port_and_network_isolation():
    backend = COMPOSE["services"]["backend"]
    frontend = COMPOSE["services"]["frontend"]
    assert "ports" not in backend, "backend 不得发布宿主端口（只经 nginx 反代）"
    assert backend["expose"] == ["8000"]
    assert frontend["ports"] == ["127.0.0.1:${WORKAI_HOST_PORT:-8080}:80"], "frontend 仅绑回环"
    subnet = COMPOSE["networks"]["workai"]["ipam"]["config"][0]["subnet"]
    assert subnet == "172.28.0.0/24"


def test_compose_prod_version_injection_and_proxy_trust_alignment():
    for svc in ("backend", "frontend"):
        assert "${WORKAI_VERSION:?" in COMPOSE["services"][svc]["image"]
    env = COMPOSE["services"]["backend"]["environment"]
    # 信任链与固定子网同源：容器网段（nginx peer）+ 宿主回环跳（Caddy→nginx 追加的 $remote_addr）
    assert env["TRUSTED_PROXY_IPS"] == f"${{TRUSTED_PROXY_IPS:-{PROD_TRUSTED}}}"
    # 线上同源必须把正则关闭值透传进容器（漏传会静默落到开发正则）
    assert env["CORS_ORIGIN_REGEX"] == "${CORS_ORIGIN_REGEX:-}"
    assert env["CORS_ORIGINS"] == "${CORS_ORIGINS:-[]}"
    assert env["AUTH_ENABLED"] == "${AUTH_ENABLED:-true}"


def test_nginx_api_no_buffering_and_proxy_chain():
    """TD-42 服务端侧：/api 反代片段必须关缓冲/缓存并透传 XFF；三条 location 全复用。"""
    assert "proxy_buffering off;" in NGINX_API
    assert "proxy_cache off;" in NGINX_API
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in NGINX_API
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in NGINX_API
    assert NGINX.count("include /etc/nginx/snippets/api-proxy.conf;") == 3, (
        "/api/、/api/v1/auth/、/api/v1/setup/ 必须共用同一反代片段（漏一处就漏关缓冲）"
    )


def test_nginx_rate_limit_and_body_cap():
    assert "limit_req_zone $binary_remote_addr zone=auth_rl:10m rate=10r/s;" in NGINX
    assert "client_max_body_size 10m;" in NGINX
    assert NGINX.count("location ^~ /api/v1/auth/ {") == 1
    assert NGINX.count("location ^~ /api/v1/setup/ {") == 1
    assert NGINX.count("limit_req zone=auth_rl burst=20 nodelay;") == 2
    assert NGINX.count("limit_req_status 429;") == 2


def test_nginx_security_headers_match_csp_baseline():
    for directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "worker-src 'self'",
        "manifest-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
    ):
        assert directive in NGINX_HEADERS, f"CSP 缺基线指令：{directive}"
    assert "X-Content-Type-Options" in NGINX_HEADERS
    assert "Referrer-Policy" in NGINX_HEADERS
    assert "Permissions-Policy" in NGINX_HEADERS
    # nginx add_header 只在当前块无任何 add_header 时才继承上层：
    # server 1 处 + 每个自带 add_header 的 location（缓存头）各 1 处
    assert NGINX.count("include /etc/nginx/snippets/security-headers.conf;") == (
        NGINX.count("add_header Cache-Control") + 1
    )


def test_frontend_image_ships_nginx_snippets():
    df = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY nginx.conf /etc/nginx/conf.d/default.conf" in df
    assert "COPY nginx-security-headers.conf /etc/nginx/snippets/security-headers.conf" in df
    assert "COPY nginx-api-proxy.conf /etc/nginx/snippets/api-proxy.conf" in df


def test_caddyfile_tls_hsts_redirect_and_loopback_upstream():
    assert 'Strict-Transport-Security "max-age=15552000"' in CADDYFILE
    assert "reverse_proxy 127.0.0.1:8080" in CADDYFILE
    assert "redir https://" in CADDYFILE and "permanent" in CADDYFILE
    assert "-Server" in CADDYFILE


def test_backend_image_uses_proxy_aware_entrypoint():
    df = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert 'CMD ["python", "-m", "app.serve"]' in df
    src = (REPO_ROOT / "backend" / "app" / "serve.py").read_text(encoding="utf-8")
    assert "trusted_proxy_ips" in src and "proxy_headers=True" in src


def test_spa_entry_has_no_inline_script_under_csp_self():
    html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html, "CSP script-src 'self' 会拦内联脚本：主题预置已外置 /theme-init.js"
    assert '<script src="/theme-init.js"></script>' in html
    assert (REPO_ROOT / "frontend" / "public" / "theme-init.js").is_file()


# ---------- M5-E 可观测与容量：部署配置不变量 ----------


def test_nginx_json_access_log_and_request_id_map():
    """nginx 访问日志 = JSON 行打到 stdout（compose json-file 轮转）；请求 ID 白名单与后端同款。"""
    assert "log_format workai_json escape=json" in NGINX
    assert '"request_id":"$workai_req_id"' in NGINX
    assert "access_log /dev/stdout workai_json;" in NGINX
    assert "map $http_x_request_id $workai_req_id {" in NGINX
    assert '"~^[A-Za-z0-9._:-]{1,64}$" $http_x_request_id;' in NGINX
    assert "default $request_id;" in NGINX
    assert "proxy_set_header X-Request-Id $workai_req_id;" in NGINX_API


def test_compose_prod_logging_rotation_and_retention_window():
    for svc in ("backend", "frontend"):
        logging_cfg = COMPOSE["services"][svc]["logging"]
        assert logging_cfg["driver"] == "json-file", "容器日志必须走 json-file 才能按大小轮转"
        assert logging_cfg["options"] == {"max-size": "10m", "max-file": "5"}
    assert (
        COMPOSE["services"]["backend"]["environment"]["CHANGELOG_RETENTION_DAYS"]
        == "${CHANGELOG_RETENTION_DAYS:-180}"
    )


def test_backend_image_ships_operation_scripts():
    """压缩作业 / RSS 采集都要在容器里可调度：scripts 必须进镜像。"""
    df = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY scripts ./scripts" in df

