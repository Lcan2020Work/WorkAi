"""通用响应包裹、分页与游标（接口规范统一入口）。"""

import base64
from typing import Generic, List, Optional, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class PageMeta(BaseModel):
    total: Optional[int] = None
    next_cursor: Optional[str] = None
    page_size: int = 50
    server_time: Optional[str] = None


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Optional[dict] = None


class ApiResponse(BaseModel, Generic[T]):
    """统一包裹。过渡期服务端还会额外输出 detail 字段（见 core/errors.py）。"""

    data: Optional[T] = None
    meta: Optional[PageMeta] = None
    detail: Optional[str] = None
    error: Optional[ErrorBody] = None


def ok(data, meta: Optional[PageMeta] = None) -> dict:
    return {"data": data, "meta": meta.model_dump(exclude_none=True) if meta else None}


def page_ok(
    items: List,
    total: int,
    next_cursor: Optional[int],
    page_size: int,
    server_time: Optional[str] = None,
) -> dict:
    return {
        "data": items,
        "meta": PageMeta(
            total=total,
            next_cursor=encode_cursor(next_cursor) if next_cursor else None,
            page_size=page_size,
            server_time=server_time,
        ).model_dump(exclude_none=True),
    }


def encode_cursor(value: Optional[int]) -> Optional[str]:
    if not value:
        return None
    return base64.urlsafe_b64encode(str(value).encode()).decode()


def decode_cursor(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    try:
        return int(base64.urlsafe_b64decode(str(raw).encode()).decode())
    except (ValueError, TypeError):
        return None
