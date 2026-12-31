"""登录 / 刷新 / 登出（M4a，权限矩阵 §2.1 / §2.2）。

本组路由的边界：
- `GET /auth/mode` 是唯一**公开且不受开关拦截**的探测端点（前端守卫据此区分
  单机形态与登录形态，只返回布尔值）；
- `auth_enabled=false` 时登录/刷新/改密/登出统一 403（AUTH_DISABLED）——单机形态没有可登录的账号，
  开关就是唯一判据（§2.1「false 保持 local 单机形态；true 启用 /auth 全套」）；
- 本组路由**不经过** Bearer 鉴权（登录前无凭据；refresh/logout 凭 refresh token
  自证身份，access 过期后也必须退得出去）；
- 响应统一 ApiResponse 包裹（ADR-012）；错误走 AppError → 结构化 error{}。
"""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Request

from app.core.config import get_settings
from app.core.deps import authenticate, get_current_user
from app.core.errors import AppError, ErrorCode
from app.schemas.auth import (
    AuthModeOut,
    ChangePasswordRequest,
    ChangePasswordResult,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    TokenPayload,
)
from app.schemas.common import ApiResponse
from app.services import auth_service
from app.shared.sync.device_repo import register_device

router = APIRouter(prefix="/auth", tags=["auth"])


def require_auth_enabled() -> None:
    """登录功能总开关守卫（三路由共用）。"""
    if not get_settings().auth_enabled:
        raise AppError(
            "登录功能未启用（AUTH_ENABLED=false）",
            code=ErrorCode.AUTH_DISABLED,
            http_status=403,
        )


@router.get("/mode", response_model=ApiResponse[AuthModeOut])
def auth_mode():
    """公开探测登录开关（M4a 前端对接）：**不挂** require_auth_enabled。

    单机形态下前端必须能直接得知「没有登录这回事」，而不是收到 403 再猜；
    本端点只返回布尔开关，不泄露任何账号信息。
    """
    return {"data": {"auth_enabled": get_settings().auth_enabled}, "meta": None}


@router.post(
    "/login",
    response_model=ApiResponse[TokenPayload],
    dependencies=[Depends(require_auth_enabled)],
)
def login(
    payload: LoginRequest,
    request: Request,
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
):
    """用户名 + 密码换双令牌。

    失败一律 401 + 统一文案（防枚举）；连续失败达上限锁定（M-13）。
    must_change_password 用户登录成功后，业务 API 会在鉴权依赖处 403（M-15）。
    M5-E / TD-21：登录成功且带 X-Device-Id 时登记 sync_devices（失败只告警，不影响登录）。
    """
    data = auth_service.login(payload.username, payload.password, payload.device_name)
    register_device(device_id, int(data["user"]["id"]), request.headers.get("user-agent"))
    return {"data": data, "meta": None}


@router.post(
    "/refresh",
    response_model=ApiResponse[TokenPayload],
    dependencies=[Depends(require_auth_enabled)],
)
def refresh(payload: RefreshRequest):
    """refresh 轮换：旧令牌立即撤销并签发新令牌；已撤销令牌再用 = 重放（M-14）。"""
    return {"data": auth_service.refresh(payload.refresh_token), "meta": None}


@router.post(
    "/change-password",
    response_model=ApiResponse[ChangePasswordResult],
    dependencies=[Depends(require_auth_enabled), Depends(authenticate)],
)
def change_password(payload: ChangePasswordRequest):
    """改密（M-15 的出口）：需带 Bearer JWT；旧密码确认身份。

    成功后：must_change_password 清除、全部 refresh 会话撤销、旧 access token
    因 ver 变化立即失效——前端应直接用新密码重新登录（relogin_required）。
    authenticate 对本路径豁免「首登 403」检查，否则首登用户永远改不了密。
    """
    user = get_current_user()
    return {
        "data": auth_service.change_password(int(user.id), payload.old_password, payload.new_password),
        "meta": None,
    }


@router.post(
    "/logout",
    response_model=ApiResponse[dict],
    dependencies=[Depends(require_auth_enabled)],
)
def logout(payload: LogoutRequest):
    """只撤销当前 refresh token（幂等）；绝不清理本地库与离线队列（需求 13 红线）。"""
    return {"data": auth_service.logout(payload.refresh_token), "meta": None}
