"""首位超级管理员引导（M4a，权限矩阵 §2.4）。

本组路由的边界：
- 不经过 Bearer 鉴权：引导发生在「还没有任何可登录账号」时，登录前无凭据；
- `GET /setup/status` 公开且**不挂**开关守卫（类似 /auth/mode）：单机形态
  必须能直接得到 needs_bootstrap=false，而不是收到 403 再猜；
- `POST /setup/superadmin` 挂开关守卫：仅 auth_enabled=true 时可达；是否
  已被初始化由 service 在事务内复核（重复调用 409 SETUP_ALREADY_DONE）；
- 响应统一 ApiResponse 包裹（ADR-012）：创建成功返回与 /auth/login 同形的
  TokenPayload（创建即登录），接管询问走既有的幂等端点 /admin/adopt-local-data。
"""

from fastapi import APIRouter, Depends

from app.api.v1.routers.auth import require_auth_enabled
from app.schemas.auth import TokenPayload
from app.schemas.common import ApiResponse
from app.schemas.setup import BootstrapRequest, SetupStatusOut
from app.services import setup_service

router = APIRouter(prefix="/setup", tags=["setup"])


@router.get("/status", response_model=ApiResponse[SetupStatusOut])
def setup_status():
    """公开探测是否需要首位超管引导（前端守卫唯一判据，只返回布尔值）。"""
    return {"data": setup_service.bootstrap_status(), "meta": None}


@router.post(
    "/superadmin",
    response_model=ApiResponse[TokenPayload],
    dependencies=[Depends(require_auth_enabled)],
)
def create_superadmin(payload: BootstrapRequest):
    """一次性创建首位超级管理员：仅库中没有任何非虚拟用户时允许。"""
    return {
        "data": setup_service.create_superadmin(
            username=payload.username,
            password=payload.password,
            display_name=payload.display_name,
            device_name=payload.device_name,
        ),
        "meta": None,
    }
