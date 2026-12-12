"""统一错误与响应码（ADR-012）。

兼容策略：新响应同时输出 `detail`（旧 api/client.ts 拦截器读它）与结构化 `error{}`，
M1 前端切完后可移除 detail 字段。旧路由的 HTTPException 保持原样，不受影响。
"""

import logging
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("workai.api")

# 422 直接写字面量：starlette 各版本常量名不同（UNPROCESSABLE_ENTITY / UNPROCESSABLE_CONTENT），
# 引用常量会触发弃用告警且不利于跨版本运行。
HTTP_422 = 422


class ErrorCode:
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    FORBIDDEN = "FORBIDDEN"
    UNAUTHORIZED = "UNAUTHORIZED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    DB_UNAVAILABLE = "DB_UNAVAILABLE"
    # 鉴权细分（M4a，权限矩阵 §2.1）：前端据此决定「刷新令牌 / 重新登录 / 引导改密」
    AUTH_DISABLED = "AUTH_DISABLED"
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_ACCOUNT_LOCKED = "AUTH_ACCOUNT_LOCKED"
    AUTH_ACCOUNT_INACTIVE = "AUTH_ACCOUNT_INACTIVE"
    AUTH_TOKEN_INVALID = "AUTH_TOKEN_INVALID"
    AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED"
    AUTH_REFRESH_REPLAY = "AUTH_REFRESH_REPLAY"
    AUTH_PASSWORD_CHANGE_REQUIRED = "AUTH_PASSWORD_CHANGE_REQUIRED"
    AUTH_WEAK_PASSWORD = "AUTH_WEAK_PASSWORD"
    # 权限点 / 数据范围拒绝（M4a 第 3 步，权限矩阵 §2.2）：403 但与登录态无关，
    # 前端不得据此引导重新登录（与 AUTH_* 的 401 语义严格区分）。
    ACL_DENIED = "ACL_DENIED"
    # 频控拒绝（TD-43）：429，窗口额度耗尽，稍后可重试；与权限拒绝语义严格区分。
    TOOL_RATE_LIMITED = "TOOL_RATE_LIMITED"
    # 首位超管引导（§2.4）：仅在库中无非虚拟用户时开放一次，重复调用 409。
    SETUP_ALREADY_DONE = "SETUP_ALREADY_DONE"


class AppError(Exception):
    code = ErrorCode.INTERNAL_ERROR
    http_status = status.HTTP_400_BAD_REQUEST

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        http_status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if http_status:
            self.http_status = http_status
        self.details = details or {}


class ValidationError(AppError):
    code = ErrorCode.VALIDATION_ERROR
    http_status = HTTP_422


class NotFoundError(AppError):
    code = ErrorCode.NOT_FOUND
    http_status = status.HTTP_404_NOT_FOUND


class ConflictError(AppError):
    code = ErrorCode.CONFLICT
    http_status = status.HTTP_409_CONFLICT


class ForbiddenError(AppError):
    code = ErrorCode.FORBIDDEN
    http_status = status.HTTP_403_FORBIDDEN


class RateLimitError(AppError):
    """429 频控拒绝（TD-43）：滚动窗口额度耗尽，稍后可重试，不改变业务状态。"""

    code = ErrorCode.TOOL_RATE_LIMITED
    http_status = status.HTTP_429_TOO_MANY_REQUESTS


class UnauthorizedError(AppError):
    """401 基类（M4a）：具体场景传 code=ErrorCode.AUTH_* 细分。"""

    code = ErrorCode.UNAUTHORIZED
    http_status = status.HTTP_401_UNAUTHORIZED


def _payload(exc: AppError) -> dict:
    return {
        "data": None,
        "meta": None,
        "detail": exc.message,
        "error": {"code": exc.code, "message": exc.message, "details": exc.details},
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        if exc.http_status >= 500:
            logger.error("AppError %s: %s", exc.code, exc.message)
        return JSONResponse(status_code=exc.http_status, content=_payload(exc))

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        body = {
            "data": None,
            "meta": None,
            "detail": "请求参数校验失败",
            "error": {
                "code": ErrorCode.VALIDATION_ERROR,
                "message": "请求参数校验失败",
                "details": {"errors": exc.errors()[:5]},
            },
        }
        return JSONResponse(status_code=HTTP_422, content=body)

    @app.exception_handler(Exception)
    async def _handle_unhandled(request: Request, exc: Exception) -> JSONResponse:
        # 记录真实原因，但对外不泄漏堆栈与路径
        logger.exception("未处理异常 %s %s: %s", request.method, request.url.path, exc)
        body = {
            "data": None,
            "meta": None,
            "detail": "服务器内部错误",
            "error": {"code": ErrorCode.INTERNAL_ERROR, "message": "服务器内部错误", "details": {}},
        }
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content=body)
