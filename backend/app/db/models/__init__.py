"""模型注册出口：import 本包即获得 Base 与全部表（create_all / alembic 依赖此处）。"""

from app.db.models.base import Base, Baseline, apply_patch, now_utc
from app.db.models.auth import AuditLog, DATA_SCOPE, Group, GroupMember, RefreshToken, Role, User, Visibility
from app.db.models.sync import ChangeLog, Notification, SyncConflict, SyncDevice
from app.db.models.work import (
    API_SUBTASK_ORDER_BASE,
    OPEN_STATUSES,
    OUTCOME_KINDS,
    PROGRESS_EXCLUDED_STATUSES,
    TASK_PRIORITIES,
    TASK_STATUSES,
    WORK_STATUSES,
    Project,
    Subtask,
    Tag,
    Task,
    TaskTag,
    TimeEntry,
)

__all__ = [
    "Base",
    "Baseline",
    "apply_patch",
    "now_utc",
    "User",
    "Group",
    "GroupMember",
    "Role",
    "Visibility",
    "DATA_SCOPE",
    "AuditLog",
    "RefreshToken",
    "Project",
    "Task",
    "Subtask",
    "Tag",
    "TaskTag",
    "TimeEntry",
    "TASK_STATUSES",
    "OPEN_STATUSES",
    "PROGRESS_EXCLUDED_STATUSES",
    "TASK_PRIORITIES",
    "OUTCOME_KINDS",
    "WORK_STATUSES",
    "API_SUBTASK_ORDER_BASE",
    "ChangeLog",
    "SyncConflict",
    "SyncDevice",
    "Notification",
]
