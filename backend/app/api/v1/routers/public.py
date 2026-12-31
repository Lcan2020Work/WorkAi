"""公开分享面（M3-A，知识库与度量 §六）。

- **短链即凭据**：`token_urlsafe(16)`（22 字符 / 122 bit）不可枚举，可随时撤销；
  与 auth/setup 同列挂载在业务鉴权组之外——匿名访客无 JWT 也能读；
- view 按「同 IP + 同文档 + 本地日」去重（D-25）；download / share 每次计数；
- 隐私：只存 `sha256(ip|yyyymmdd|盐)[:32]` 的 visitor_hash，**不留 IP 明文**。
"""

import hashlib
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from app.core import clock
from app.core.config import get_settings
from app.core.deps import get_uow
from app.db.uow import UnitOfWork
from app.modules.growth import service
from app.modules.growth.schemas import PublicDocumentOut

router = APIRouter(prefix="/pub", tags=["pub"])


def _visitor_hash(request: Request) -> str:
    """访客指纹（§六）：IP + 本地日 + 盐 的单向摘要，只用于当日去重。

    反代形态（M5-B / TD-39）：`request.client.host` 已由 uvicorn
    ProxyHeadersMiddleware 按 `TRUSTED_PROXY_IPS` 信任链从 X-Forwarded-For
    解析回真实客户端 IP（入口 app/serve.py）；本函数**不自行解析 XFF**，
    避免不可信来源伪造请求头即绕过当日去重。
    """
    ip = request.client.host if request.client else "0.0.0.0"
    day = clock.local_today().strftime("%Y%m%d")
    salt = get_settings().jwt_secret or "workai-local"
    return hashlib.sha256(f"{ip}|{day}|{salt}".encode("utf-8")).hexdigest()[:32]


@router.get("/{token}/download", response_class=PlainTextResponse)
def download_public_document(
    token: str,
    request: Request,
    uow: UnitOfWork = Depends(get_uow),
):
    """下载原文（Markdown 附件头）；每次 +1 download（§3.3）。"""
    row, data = service.get_public_document(uow, token)
    service.record_download(uow, row, _visitor_hash(request))
    filename = quote(f"{data['title'] or 'document'}.md")
    return PlainTextResponse(
        data["body"] or "",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/{token}", response_model=PublicDocumentOut)
def read_public_document(
    token: str,
    request: Request,
    uow: UnitOfWork = Depends(get_uow),
):
    """匿名读公开文档：只返回展示字段（title/body/published_at/author）。"""
    row, data = service.get_public_document(uow, token)
    service.record_view(uow, row, _visitor_hash(request))
    return data