"""同步设备登记（M5-E / TD-21 / PROD §5.5）：登录或同步请求按 X-Device-Id upsert sync_devices。

TD-21 的原始缺口是「sync_devices 表已建、全仓无写入方」：设备清单只存在于模型里。
本模块是唯一写入方：
  - 登录成功（POST /auth/login，带 X-Device-Id）登记一次；
  - 同步请求（GET /sync/state、POST /sync/push，带 X-Device-Id）刷新 last_seen_at，
    push 过的顺带落 last_pushed_at 并更新 last_cursor。

不新建对外接口（PROD §5.5）——设备信息随 /sync/state 响应回给本设备（`device` 字段）。
写入失败只告警不阻断登录/同步：设备清单是旁路观测，不是业务前置。
"""

import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import SyncDevice
from app.db.models.base import now_utc

logger = logging.getLogger("workai.sync")

PLATFORM_WEB = "web"
PLATFORM_ELECTRON = "electron"
PLATFORM_ANDROID = "android"


def platform_from_ua(user_agent: Optional[str]) -> str:
    """从 User-Agent 推设备形态（web/electron/android）；认不出的一律按 web。"""
    ua = (user_agent or "").lower()
    if "electron" in ua:
        return PLATFORM_ELECTRON
    if "android" in ua:
        return PLATFORM_ANDROID
    return PLATFORM_WEB


def serialize_device(row: SyncDevice) -> dict:
    """设备摘要（/sync/state 的 device 字段口径，时间统一 ISO 字符串）。"""
    return {
        "device_key": row.device_key,
        "name": row.name,
        "platform": row.platform,
        "last_cursor": int(row.last_cursor or 0),
        "last_pushed_at": row.last_pushed_at.isoformat() if row.last_pushed_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
    }


class DeviceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, device_key: str) -> Optional[SyncDevice]:
        stmt = select(SyncDevice).where(SyncDevice.device_key == device_key)
        return self._session.execute(stmt).scalar_one_or_none()

    def touch(
        self,
        device_key: str,
        *,
        user_id: Optional[int] = None,
        user_agent: Optional[str] = None,
        cursor: Optional[int] = None,
        pushed: bool = False,
        now: Optional[datetime] = None,
    ) -> SyncDevice:
        """按 device_key upsert：首见建行，再见刷新 last_seen_at/游标/来源。"""
        stamp = now or now_utc()
        row = self.get(device_key)
        if row is None:
            row = SyncDevice(device_key=device_key, last_cursor=0)
            try:
                with self._session.begin_nested():  # savepoint：并发首见撞唯一键不脏外层事务
                    self._session.add(row)
                    self._session.flush()
            except IntegrityError:
                row = self.get(device_key)
                if row is None:
                    raise
        ua = (user_agent or "").strip()
        if ua:
            row.name = ua[:80]  # 模型列宽 80：存 UA 摘要供人辨认，不单设 ua 列
            row.platform = platform_from_ua(ua)
        elif not row.platform:
            row.platform = PLATFORM_WEB
        if user_id is not None:
            row.user_id = user_id
        if cursor is not None and cursor > int(row.last_cursor or 0):
            row.last_cursor = int(cursor)
        row.last_seen_at = stamp
        if pushed:
            row.last_pushed_at = stamp
        return row


def register_device(
    device_key: Optional[str], user_id: Optional[int], user_agent: Optional[str] = None
) -> None:
    """登录成功后的设备登记（独立事务；任何失败只告警不抛——登录不能被旁路观测拖垮）。"""
    key = (device_key or "").strip()[:64]
    if not key:
        return
    from app.db.uow import UnitOfWork  # 延迟导入：uow → device_repo 是模块级依赖，反向会成环

    try:
        with UnitOfWork() as uow:
            uow.devices.touch(key, user_id=user_id, user_agent=user_agent)
    except Exception:  # noqa: BLE001 —— 设备登记是旁路观测，失败不影响登录主流程
        logger.warning("设备登记失败 device=%s", key, exc_info=True)
