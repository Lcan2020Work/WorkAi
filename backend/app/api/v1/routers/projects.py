"""项目接口（M1 只读 → M2-A 解锁写接口）。

M1 刻意不建写接口的三条理由，在 M2-A 已全部解除：
1. 同步协议只认 task（`entity != "task"` → `SYNC_ENTITY_UNSUPPORTED`）——
   本批已扩 `entity:'project'`（sync/service.py 的 entity→handler 分发）；
2. 写路径照抄已验证链路——幂等 / 乐观锁 / 软删墓碑整套已在 tasks 与信息域跑通；
3. 验收口径已过时——M2 §四 要求项目写入口。

写接口的归属校验从简：只能写自己的项目（权限点 `task:write`，与 events 同口径——
权限矩阵未单列 project 域，不发明新权限点）。
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, Header, Query

from app.core import clock
from app.core.deps import get_current_user_id, get_uow
from app.core.errors import NotFoundError
from app.core.policies import require
from app.db.models import Project, User
from app.db.uow import UnitOfWork
from app.modules.work import project_service
from app.schemas.common import PageMeta, ok
from app.schemas.project import (
    ProjectCreate,
    ProjectItemOut,
    ProjectListOut,
    ProjectOut,
    ProjectPatch,
    ProjectStatsOut,
)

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
    items: List[ProjectOut] = [_serialize(p, uow, owner_id, today, with_stats=with_stats) for p in projects]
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
        "data": _serialize(project, uow, owner_id, clock.local_today(), with_stats=with_stats),
        "meta": None,
    }


# ── 写接口（M2-A）────────────────────────────────────────────────────────
@router.post("", response_model=ProjectItemOut, status_code=201)
def create_project(
    payload: ProjectCreate,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """新建项目：重名显式 409 `PROJECT_NAME_DUPLICATED`（不静默复用）。"""
    data = project_service.create_project(
        uow, user.id, payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id, device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.patch("/{project_id}", response_model=ProjectItemOut)
def patch_project(
    project_id: int,
    payload: ProjectPatch,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    data = project_service.update_project(
        uow, user.id, project_id, payload.model_dump(exclude_unset=True),
        client_op_id=client_op_id, device_id=device_id,
    )
    return {"data": data, "meta": None}


@router.delete("/{project_id}", response_model=None)
def delete_project(
    project_id: int,
    user: User = Depends(require("task:write")),
    uow: UnitOfWork = Depends(get_uow),
    device_id: Optional[str] = Header(default=None, alias="X-Device-Id"),
    client_op_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """软删项目（status → archived，墓碑进 change_log）；任务归属由 FK SET NULL 解除。"""
    project_service.delete_project(
        uow, user.id, project_id, client_op_id=client_op_id, device_id=device_id
    )
    return {"data": None, "meta": None}
