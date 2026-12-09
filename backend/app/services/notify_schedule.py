"""提醒时段（M4b-E，AI助手与数据管理 §七）：全局作业到点时刻的唯一真源。

`app_settings['notify.schedule']` 存 `{"overdue_at": "09:30", "review_reminder_at": "18:30"}`
（本地时区 HH:MM）。两个消费方必须同源：
- `jobs.run_due` 每轮经 `job_times()` 取到点时刻（keeper 与 run_job.py 共用）；
- `/settings/notify` 的 GET/PUT 读写同一个键（PUT 需 `settings:*`，写审计）。

读路径永不炸：存量值缺键/非法一律回落默认（与 metrics_service.normalize_weights
同款收敛纪律）。
"""

from datetime import time
from typing import Any, Dict

from app.core.clock import is_hhmm
from app.db.models.setting import get_setting, put_setting

NOTIFY_KEY = "notify.schedule"
DEFAULTS = {"overdue_at": "09:30", "review_reminder_at": "18:30"}
# 时段键 → 作业名（jobs.RUNNERS 的键）：两个作业与两个时段一一对应
JOB_BY_KEY = {"overdue_at": "overdue_alerts", "review_reminder_at": "review_reminder"}


def normalize(raw: Any) -> Dict[str, str]:
    """任意存量值 → 两键合法 HH:MM（非法/缺失回默认）。"""
    out: Dict[str, str] = {}
    for key, default in DEFAULTS.items():
        value = raw.get(key) if isinstance(raw, dict) else None
        out[key] = value if is_hhmm(value) else default
    return out


def read() -> Dict[str, str]:
    return normalize(get_setting(NOTIFY_KEY, None))


def write(schedule: Dict[str, str]) -> Dict[str, str]:
    data = normalize(schedule)
    put_setting(NOTIFY_KEY, data)
    return data


def job_times() -> Dict[str, time]:
    """作业名 → 本地到点 time（jobs.run_due 的消费点；键与 jobs.RUNNERS 对齐）。"""
    return {JOB_BY_KEY[key]: time.fromisoformat(value) for key, value in read().items()}