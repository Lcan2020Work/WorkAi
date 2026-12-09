"""每日定点作业骨架（M4b-A；AI助手与数据管理 §5.3 / D-34）。

A 批只落「幂等标记 + 手动兜底入口」骨架：两个作业（overdue_alerts /
review_reminder）的业务实现随 M4b-C 接入 keeper（template_runner 扩展）。

纪律：
- 幂等键 `app_settings['job_done:<name>:<YYYY-MM-DD>']`（本地日界，clock.py 换算）；
- keeper 与 `scripts/run_job.py` 共用本模块函数——不允许两条实现漂移（L-03/L-04）。
"""

from datetime import date
from typing import Any, Dict, Optional

from app.core import clock
from app.db.models.setting import get_setting, put_setting

JOB_NAMES = ("overdue_alerts", "review_reminder")


def marker_key(name: str, day: date) -> str:
    return f"job_done:{name}:{day.isoformat()}"


def is_done(name: str, day: date) -> bool:
    return bool(get_setting(marker_key(name, day), False))


def mark_done(name: str, day: date) -> None:
    put_setting(marker_key(name, day), True)


def run(name: str, day: Optional[date] = None, *, force: bool = False) -> Dict[str, Any]:
    """执行一次作业（同日同名幂等）。

    A 批返回 `status='skipped'` + `reason='not_implemented'`：作业业务在 M4b-C 落地，
    这里先把调用面、幂等键与手动入口固化，keeper 扩展时只替换本函数体。
    """
    if name not in JOB_NAMES:
        raise ValueError(f"未知作业：{name}（可选：{', '.join(JOB_NAMES)}）")
    target = day or clock.local_today()
    if not force and is_done(name, target):
        return {"job": name, "date": target.isoformat(), "status": "already_done"}
    mark_done(name, target)
    return {
        "job": name,
        "date": target.isoformat(),
        "status": "skipped",
        "reason": "not_implemented",
    }