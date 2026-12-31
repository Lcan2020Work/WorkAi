"""Unit of Work：一个用例 = 一个事务，仓储共享同一会话。

用法（路由依赖）：
    @router.post("")
    def create(payload: X, uow: UnitOfWork = Depends(get_uow)):
        ...   # 正常返回即 commit，抛异常即 rollback
"""

from types import TracebackType
from typing import Optional, Type

from sqlalchemy.orm import Session

from app.db.engine import new_session
from app.modules.assistant.repo import ConversationRepository
from app.modules.growth.repo import (
    DocumentRepository,
    ExperienceRepository,
    RankingRepository,
    ReviewRepository,
)
from app.modules.info.repo import CaptureRepository, EventRepository, MaterialRepository, RecurrenceRepository
from app.modules.info.file_repo import FileNodeRepository, FileRootRepository
from app.modules.work.task_repo import TaskRepository
from app.repositories.project_repo import ProjectRepository
from app.shared.sync.changelog_repo import ChangeLogRepository
from app.shared.sync.conflict_repo import ConflictRepository
from app.shared.sync.device_repo import DeviceRepository


class UnitOfWork:
    def __init__(self, session: Optional[Session] = None) -> None:
        self._external = session is not None
        self.session: Session = session or new_session()
        self.tasks = TaskRepository(self.session)
        self.projects = ProjectRepository(self.session)
        # 信息域（M2-A）：三表同构，仓储只声明模型与白名单
        self.captures = CaptureRepository(self.session)
        self.materials = MaterialRepository(self.session)
        self.events = EventRepository(self.session)
        # 日程重复规则（TD-37）：系列真源，物化写 events
        self.recurrences = RecurrenceRepository(self.session)
        # 文件域（M2-C）：根副本 + 派生索引（不进 change_log，D-20）
        self.file_roots = FileRootRepository(self.session)
        self.file_nodes = FileNodeRepository(self.session)
        # 复盘与知识域（M3-A）：review/experience 进 sync；document 在线写（D-24）
        self.reviews = ReviewRepository(self.session)
        self.documents = DocumentRepository(self.session)
        self.experience = ExperienceRepository(self.session)
        self.ranking = RankingRepository(self.session)
        # AI 助手域（M4b-A）：对话/消息纯在线，不进 sync 不写 change_log（D-28）
        self.conversations = ConversationRepository(self.session)
        self.changes = ChangeLogRepository(self.session)
        self.conflicts = ConflictRepository(self.session)
        # 设备清单（M5-E / TD-21）：登录与同步请求按 X-Device-Id upsert
        self.devices = DeviceRepository(self.session)

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()

    def close(self) -> None:
        if not self._external:
            self.session.close()

    def __enter__(self) -> "UnitOfWork":
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> bool:
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False  # 不吞异常，交给上层错误处理器
