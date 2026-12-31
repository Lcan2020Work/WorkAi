"""可观测最小集（M5-E / PROD §5.5 / ADR-014）：请求 ID + 访问日志 + 慢请求告警。

三条职责合在一个中间件里，原因：
  - 请求 ID 必须与访问日志同源（同一条请求、同一个值），分开做必然对不上；
  - 慢请求阈值要读请求方法（读/写两套）与最终状态码，只有包住整个 ASGI 调用才拿得到。

约定：
  - 入站 `X-Request-Id` 合法（`[A-Za-z0-9._:-]{1,64}`）则沿用——反代（nginx 的
    `map $http_x_request_id` + `proxy_set_header X-Request-Id`）生成的 ID 由此透传；
    缺失/非法（含换行/空格注入）则回退服务端生成 32 hex（uuid4）；
  - 响应头回写 `X-Request-Id`，与日志里的 request_id 一致（浏览器 Network 面板可对日志）；
  - 日志命名空间 `workai.access`（每请求一行 INFO）与 `workai.http`（慢请求 WARNING）；
  - `record.request_id` 由 LogRecordFactory 注入：消息里没写 request_id 的既有业务日志
    （workai.* 全部）也会自动带上当前请求 ID，实现「反代日志 ↔ 业务日志」串链。
"""

from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar
from time import perf_counter
from typing import TYPE_CHECKING, Optional

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

if TYPE_CHECKING:  # pragma: no cover —— 仅类型标注，避免核心模块反向依赖 fastapi
    from fastapi import FastAPI

    from app.core.config import Settings

REQUEST_ID_HEADER = "X-Request-Id"
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# 白名单字符 + 长度上限：外部输入只放行安全子集，换行/引号/空格一律拒绝（防日志注入）
_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

_request_id: ContextVar[str] = ContextVar("workai_request_id", default="-")

logger_access = logging.getLogger("workai.access")
logger_slow = logging.getLogger("workai.http")

_factory_installed = False


def get_request_id() -> str:
    """当前请求的 ID；不在请求上下文（启动钩子/脚本）时返回 "-"。"""
    return _request_id.get()


def sanitize_request_id(raw: Optional[str]) -> Optional[str]:
    """入站 X-Request-Id 白名单清洗：合法返回原值，否则 None（调用方回退生成）。

    头是外部输入，直接拼进日志行就是日志注入（伪造行、拆行打乱解析）；
    nginx 侧有同款正则兜底（frontend/nginx.conf 的 map），两侧口径保持一致。
    """
    if not raw:
        return None
    value = raw.strip()
    if not _ID_RE.match(value):
        return None
    return value


def install_request_id_factory() -> None:
    """LogRecordFactory 注入 record.request_id（幂等；与 main.py basicConfig 的格式配套）。"""
    global _factory_installed
    if _factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        if not hasattr(record, "request_id"):
            record.request_id = _request_id.get()
        return record

    logging.setLogRecordFactory(factory)
    _factory_installed = True


class RequestContextMiddleware:
    """纯 ASGI 中间件：请求 ID 透传/生成/回写 + 访问日志 + 慢请求告警。

    add_middleware 顺序决定包裹层次：main.py 在 install_cors 之后再挂本中间件，
    它位于 CORS 外层——跨源预检被拒（400）与业务 500 都能被访问日志看到，
    否则排查时日志里一片空白。
    """

    def __init__(self, app: ASGIApp, *, slow_read_ms: int = 200, slow_write_ms: int = 500) -> None:
        self.app = app
        self.slow_read_ms = slow_read_ms
        self.slow_write_ms = slow_write_ms

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)  # websocket / lifespan 不参与
            return

        headers = Headers(scope=scope)
        request_id = sanitize_request_id(headers.get("x-request-id")) or uuid.uuid4().hex
        method = scope.get("method", "-")
        path = scope.get("path", "-")
        token = _request_id.set(request_id)
        started = perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message.get("status", 0))
                # 响应头回写：与访问日志同值（MutableHeaders 存在则覆盖，不产生重复头）
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (perf_counter() - started) * 1000.0
            status = status_holder["status"]
            logger_access.info(
                "method=%s path=%s status=%s duration_ms=%.1f request_id=%s",
                method,
                path,
                status,
                duration_ms,
                request_id,
            )
            is_read = method in READ_METHODS
            threshold = self.slow_read_ms if is_read else self.slow_write_ms
            if threshold > 0 and duration_ms >= threshold:
                logger_slow.warning(
                    "慢请求 method=%s path=%s status=%s duration_ms=%.1f threshold_ms=%d request_id=%s",
                    method,
                    path,
                    status,
                    duration_ms,
                    threshold,
                    request_id,
                )
            # reset 必须在两条日志之后：否则 record.request_id 回落 "-"（访问日志自身无法按属性串链）
            _request_id.reset(token)


def install_observability(target: "FastAPI", cfg: "Optional[Settings]" = None) -> None:
    """挂载观测中间件（抽成函数便于用例重建独立 FastAPI，不依赖模块级 app）。"""
    if cfg is None:
        from app.core.config import get_settings

        cfg = get_settings()
    install_request_id_factory()
    target.add_middleware(
        RequestContextMiddleware,
        slow_read_ms=int(cfg.slow_request_read_ms),
        slow_write_ms=int(cfg.slow_request_write_ms),
    )
