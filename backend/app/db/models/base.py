"""模型基线：所有业务表统一带 owner / 时间戳 / 软删除 / 版本 / ext。

约定（ADR-011）：
- 时间戳一律存 UTC naive，跨设备同步以 UTC 为基准；
- 业务日期（work_date / due_date / day）存本地日历日 Date，不做时区换算；
- patch 语义：字段出现即写入，值为 None 表示「显式清空」（修复技术债 D8）。
"""
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, Optional
from uuid import UUID

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now_utc() -> datetime:
    """UTC naive：SQLite 不支持 tz-aware 存储，统一去时区后入库。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ── DB 级默认值 ───────────────────────────────────────────────
# 为什么 default 之外还要 server_default：Python 端 default 只在走 ORM 时生效，
# 迁移/导入/备份恢复等 raw SQL 写入会直接撞 NOT NULL（M0 实跑踩过：
# NOT NULL constraint failed: tasks.plan_min）。schema 自洽比"记得写全列"可靠。
# CURRENT_TIMESTAMP 在 SQLite 为 UTC，与 now_utc() 一致；PG 下为服务器本地时间，
# 仅作兜底，应用层始终显式传值。
TS_DEFAULT = text("CURRENT_TIMESTAMP")


def _json_default(obj: Any) -> Any:
    """JSON 列写库前的兜底：date/datetime/Decimal/UUID/set 都能落盘。"""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, UUID):
        return str(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=str)
    return str(obj)


def json_dumps(value: Any) -> str:
    """全库唯一 JSON 序列化入口（在 engine.create_engine(json_serializer=...) 注入）。

    为什么需要：change_log.patch 里带 date/datetime（如 {"due_date": date(2026,12,31)}），
    默认 json.dumps 直接 TypeError → 接口 500（M0 实跑踩过）。
    ensure_ascii=False 让中文直存，便于人工排查变更流。
    """
    return json.dumps(value, ensure_ascii=False, default=_json_default)


class Base(DeclarativeBase):
    """全局唯一 Base，所有模型模块共用同一 MetaData（多 Base 会导致关系解析失败）。"""


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=now_utc, server_default=TS_DEFAULT
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=now_utc,
        onupdate=now_utc,
        server_default=TS_DEFAULT,
    )


class OwnerMixin:
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )


class SoftDeleteMixin:
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class VersionMixin:
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class ExtMixin:
    """模块私有扩展位，避免为小字段频繁改表。"""

    ext: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)


class Baseline(TimestampMixin, OwnerMixin, SoftDeleteMixin, VersionMixin, ExtMixin):
    """业务表基线：身份归属 + 同步所需的时间戳/软删/版本。"""

    __abstract__ = True


# 不可置空的字段：patch 传 None 时必须报错而不是写坏数据
NOT_NULLABLE = {"title", "status", "priority", "work_date", "name"}


def apply_patch(instance: Any, patch: Dict[str, Any], allowed: Iterable[str]) -> Dict[str, Any]:
    """按 patch 语义赋值：键存在即赋值（None 即清空）；返回真实变更供 change_log 记录。"""
    allowed_set = set(allowed)
    changed: Dict[str, Any] = {}
    for key, value in patch.items():
        if key not in allowed_set:
            continue
        if value is None and key in NOT_NULLABLE:
            raise ValueError(f"字段 {key} 不允许清空")
        current = getattr(instance, key, None)
        if current == value:
            continue
        setattr(instance, key, value)
        changed[key] = value
    return changed
