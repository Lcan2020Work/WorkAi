"""项目接口（M1 **只读**，工作中心.md §四.4）。

只建 GET 一个方法族，写接口刻意留到后面，三条理由（不是"来不及"）：

1. **同步协议只认 task**：`shared/sync/service.push_ops` 对 `entity != "task"` 直接回
   `SYNC_ENTITY_UNSUPPORTED`（service.py L101），前端 `types/sync.ts` 的
   `SyncEntity` 也只有 `'task' | 'unknown'`。项目一旦能写，服务端就会往
   `change_log` 里塞没人能应用的记录——多端 projects 从此各写各的且静默无报错，
   比"没有写接口"糟得多（PRINCIPLES §二.3 不容忍静默丢数据）。
2. **写路径该照抄已验证的链路**：幂等（`Idempotency-Key`）、乐观锁（`base_version`
   → 409 冲突留存）、软删墓碑这套刚在 tasks 上跑通并配了单测，第二个实体接入应当
   单独一次改动，而不是和首屏切换混在同一个迭代里同时动两处。
3. **§八 验收口径没有一条要求项目可写**；建项目仍走既有
   `ProjectRepository.get_or_create_by_name()`（任务/日志挂靠时隐式建），入口不变。

因此 §六 表里的 `PROJECT_NAME_REQUIRED` 一并推迟——不发明这一轮用不到的错误码。
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from app.core import clock
from app.core.deps import get_current_user_id, get_uow
from app.core.errors import NotFoundError
from app.db.models import Project
from app.db.uow import UnitOfWork
from app.schemas.common import PageMeta, ok
from app.schemas.project import ProjectItemOut, ProjectListOut, ProjectOut, ProjectStatsOut

router = APIRouter(prefix="/projects", tags=["projects"])


def _serialize(
    project: Project,
    uow: UnitOfWork,
    owner_id: Optional[int],
    today,
    *,
    with_stats: bool,
) -> ProjectOut:
    out = ProjectOut.model_validate(project)
    if with_stats:
        stats = uow.projects.stats(project.id, owner_id, today=today)
        out.stats = ProjectStatsOut(**stats)
    return out


@router.get("", response_model=ProjectListOut)
def list_projects(
    status: Optional[str] = Query(default=None, description="精确等于：active/paused/archived"),
    include_archived: bool = Query(default=False, description="未给 status 时是否含 archived"),
    recent_first: bool = Query(default=False, description="按 updated_at DESC，首屏卡片口径"),
    with_stats: bool = Query(default=True, description="每项附 §四.4 聚合；只要 id/name 传 false"),
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """项目列表。

    M1 不分页：项目是有限小集合（十位数），游标分页只会让「卡片数 == 明细条数」这条
    一致性锚点（§四.4）多一个"两边是否同页"的前提。若将来必须分页，锚点断言要同时改
    成 `meta.total` 而不是条数，否则会把"截断"误判成"不一致"。

    `today` 在这里也必须由 `clock.local_today()` 注入（§五.4 时间基准唯一），
    否则每项的 `overdue_count` 会退回 null——那不是"没有逾期"，是"没算"。
    """
    projects = uow.projects.list(
        owner_id,
        include_archived=include_archived,
        status=status,
        recent_first=recent_first,
    )
    today = clock.local_today()
    items: List[ProjectOut] = [
        _serialize(p, uow, owner_id, today, with_stats=with_stats) for p in projects
    ]
    # total 恒等于条数（无分页），给锚点断言一个明确可读的来源
    return ok(items, PageMeta(total=len(items)))


@router.get("/{project_id}", response_model=ProjectItemOut)
def get_project(
    project_id: int,
    with_stats: bool = Query(default=True),
    owner_id: int = Depends(get_current_user_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """不存在与不属于当前 owner 合并成同一个 404（`PROJECT_NOT_FOUND`）。

    刻意不区分「没有这行」与「有但不是你的」：这是单人本地工具，但归属校验不能省
    （M5 多用户后它就是越权读取的唯一屏障），而把两者分开等于告诉调用方哪一行存在。
    """
    project = uow.projects.get(project_id, owner_id)
    if project is None:
        raise NotFoundError("项目不存在", code="PROJECT_NOT_FOUND")
    return {
        "data": _serialize(
            project, uow, owner_id, clock.local_today(), with_stats=with_stats
        ),
        "meta": None,
    }
