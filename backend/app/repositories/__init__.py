"""仓储层：只负责 ORM 读写，不含业务规则（规则在 services 层）。

B7-β 起 TaskRepository 迁 modules/work/task_repo、ChangeLog/Conflict 迁 shared/sync；
本包只留未迁域（project）与后续待迁仓储。
"""

from app.repositories.project_repo import ProjectRepository

__all__ = ["ProjectRepository"]
