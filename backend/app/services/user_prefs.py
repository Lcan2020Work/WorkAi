"""个人偏好（M4b-E，AI助手与数据管理 §七）：`users.ext` 三键的规范化真源。

偏好刻意不复用全局 `app_settings`：那是单机 KV 语义，多人登录后会把
「我的偏好」变成「大家的偏好」（§七 口径）。写入只走 me_service；
登录令牌（auth_service）与 GET /me/preferences 共用本模块的默认值，
避免「登录首屏」与「偏好页」两处各默认一套。

三键：
- `default_page`：登录后首屏，白名单不含 `/insights`（member 不可见，防登录直达 403）；
- `card_order`：首屏卡片顺序（前端卡片键数组，未知键由前端忽略）；
- `reminder_time`：个人每日站内提醒时间（HH:MM，纯偏好；作业时段见 notify_schedule）。
"""

from typing import Any, Dict

from app.core.clock import is_hhmm

DEFAULT_PAGE = "/overview"
ALLOWED_PAGES = ("/overview", "/tasks/today", "/schedule")
DEFAULT_REMINDER_TIME = "09:30"
MAX_CARD_ORDER = 20
CARD_KEY_MAX = 40


def defaults() -> Dict[str, Any]:
    return {
        "default_page": DEFAULT_PAGE,
        "card_order": [],
        "reminder_time": DEFAULT_REMINDER_TIME,
    }


def normalize(raw: Any) -> Dict[str, Any]:
    """把 users.ext 收敛成三键合法偏好：未知键丢弃、非法值回默认。"""
    if not isinstance(raw, dict):
        return defaults()
    page = raw.get("default_page")
    if page not in ALLOWED_PAGES:
        page = DEFAULT_PAGE
    order = raw.get("card_order")
    if isinstance(order, list):
        order = [item[:CARD_KEY_MAX] for item in order if isinstance(item, str) and item][
            :MAX_CARD_ORDER
        ]
    else:
        order = []
    reminder = raw.get("reminder_time")
    if not is_hhmm(reminder):
        reminder = DEFAULT_REMINDER_TIME
    return {"default_page": page, "card_order": order, "reminder_time": reminder}