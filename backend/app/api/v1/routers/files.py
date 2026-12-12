"""文件桥后端副本（M2-C，LOCAL-BRIDGE §三/§四/§七/§八）。

执行层真源在 Electron 主进程（D-15）：`/files/roots` 是**跨端展示副本**，登记/移除
由主进程对话框产生后同步过来。本接口不提供「设置任意根」能力（对话框才是入口，
D-14）——XSS 即使能调这里，也只能改一份不参与执行的副本。

权限点沿用 `material:*`（文件管理属知识/资料域，权限矩阵未单列 file 域；与
events 沿用 `task:*` 同例，不发明新权限点）。

- `POST /files/index`：索引提交是派生数据写入（D-20），不进 change_log / 同步协议；
  `mode=full` 末页全量 diff（缺省，兼容旧客户端），`mode=incremental`（TD-33）只应用
  桥的变更行 + 显式 `removed` 删除清单；
- `POST /files/audit`：审计 best-effort、独立事务（`services/audit.py`），
  刻意不挂 UoW——与业务写事务隔离，避免 SQLite 双连接写锁等待。
"""

from fastapi import APIRouter, Depends

from app.core.deps import get_uow
from app.core.policies import require, scope_owner_ids
from app.db.models import User
from app.db.uow import UnitOfWork
from app.modules.info import file_service
from app.modules.info.schemas import (
    FileAuditReport,
    FileIndexSubmit,
    FileRootItem,
    FileRootListOut,
    FileRootRegister,
)
from app.schemas.common import ApiResponse, page_ok

router = APIRouter(prefix="/files", tags=["files"])


@router.get("/roots", response_model=FileRootListOut)
def list_roots(
    user: User = Depends(require("material:read")),
    uow: UnitOfWork = Depends(get_uow),
):
    items = file_service.list_roots(uow, scope_owner_ids(user))
    return page_ok(items, len(items), None, len(items) or 1)


@router.post("/roots", response_model=FileRootItem, status_code=201)
def register_root(
    payload: FileRootRegister,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    """登记同步（幂等：同路径重复登记返回现有行，不会 409）。"""
    data = file_service.register_root(uow, user.id, payload.model_dump(exclude_unset=True))
    return {"data": data, "meta": None}


@router.delete("/roots/{root_id}", response_model=None)
def delete_root(
    root_id: int,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    """移除根：索引物理清理 + 资料清引用归档（同事务），见 file_service.delete_root。"""
    file_service.delete_root(uow, user.id, scope_owner_ids(user), root_id)
    return {"data": None, "meta": None}


@router.post("/index", response_model=ApiResponse[dict])
def submit_index(
    payload: FileIndexSubmit,
    user: User = Depends(require("material:write")),
    uow: UnitOfWork = Depends(get_uow),
):
    """分页提交扫描结果；`final=true` 时执行全量 diff 删除（本轮未出现的行）。"""
    data = file_service.submit_index(uow, scope_owner_ids(user), payload.model_dump(exclude_unset=True))
    return {"data": data, "meta": None}


@router.post("/audit", response_model=ApiResponse[dict])
def report_audit(
    payload: FileAuditReport,
    user: User = Depends(require("material:read")),
):
    """桥操作审计上报（best-effort，不挂 UoW：审计走独立事务）。"""
    data = file_service.report_audit(user, payload.model_dump(exclude_unset=True))
    return {"data": data, "meta": None}
