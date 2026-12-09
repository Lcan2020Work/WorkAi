"""数据管理路由（M4b-D，AI助手与数据管理 §6）：备份/恢复/导出导入/存储/危险区/组管理/审计。

权限口径（§八 + 权限矩阵 §四）：
- 备份创建/列表/恢复、导出导入、存储占用 → `backup:*`（admin / super_admin）；
- db:reset / secret:rotate / registration:toggle → 仅 super_admin（_SUPER_ADMIN）；
- 组管理 → `group:manage`；审计查看 → `audit:read`（admin / super_admin）。
拒绝一律走 policies.deny：denied 审计 + 403 ACL_DENIED。
"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response, StreamingResponse

from app.core.errors import ValidationError
from app.core.policies import require
from app.db.models import User
from app.schemas.common import ApiResponse, decode_cursor, encode_cursor
from app.schemas.data_admin import (
    AuditPageOut,
    BackupListOut,
    BackupOut,
    DbResetIn,
    DbResetOut,
    GroupCreateIn,
    GroupMembersIn,
    GroupOut,
    GroupPatchIn,
    GroupWrapOut,
    ImportOut,
    RegistrationOut,
    RegistrationToggleIn,
    RestoreOut,
    SecretRotateOut,
    StorageOut,
)
from app.services import audit, audit_query, backup_service, danger_service, group_service, transfer_service

router = APIRouter(prefix="/admin", tags=["admin-data"])


# ── 备份 / 恢复（§6.1 / §6.2）────────────────────────────────────────────
@router.get("/backups", response_model=ApiResponse[BackupListOut])
def list_backups(actor: User = Depends(require("backup:read"))):
    """备份目录倒序列表 + 待应用恢复（pending）状态。"""
    return {
        "data": {
            "items": backup_service.list_backups(),
            "pending": backup_service.pending_restore_info(),
        },
        "meta": None,
    }


@router.post("/backups", status_code=201, response_model=ApiResponse[BackupOut])
def create_backup(actor: User = Depends(require("backup:create"))):
    """立即备份（sqlite3 Backup API + SHA256 清单；自动按保留策略修剪）。"""
    return {
        "data": backup_service.create_backup(actor_id=actor.id, actor_name=actor.username),
        "meta": None,
    }


@router.post("/backups/{name}/restore", response_model=ApiResponse[RestoreOut])
def restore_backup(name: str, actor: User = Depends(require("backup:restore"))):
    """第一段恢复：校验备份并落 pending，重启服务后自动应用（§6.2）。"""
    return {
        "data": backup_service.prepare_restore(name, actor_id=actor.id, actor_name=actor.username),
        "meta": None,
    }


# ── 存储占用（§6.4）──────────────────────────────────────────────────────
@router.get("/storage", response_model=ApiResponse[StorageOut])
def storage(actor: User = Depends(require("backup:read"))):
    """库体积 / 各表行数 / 备份目录占用。"""
    return {"data": backup_service.storage_stats(), "meta": None}


# ── 导出 / 导入（§6.3）──────────────────────────────────────────────────
@router.get("/export")
def export_data(
    fmt: str = Query("json", alias="format", pattern="^(json|csv)$"),
    table: Optional[str] = Query(None),
    actor: User = Depends(require("backup:read")),
):
    """全量 JSON / 单表 CSV 导出。CSV 只出不进（丢类型与结构，回灌必然失真）。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    audit.record(
        "data.export",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="database",
        target_id=fmt,
        detail=f"format={fmt} table={table or '-'}",
    )
    if fmt == "csv":
        if not table:
            raise ValidationError("CSV 导出必须指定 table 参数")
        content = transfer_service.export_csv(table)
        return Response(
            content=content.encode("utf-8-sig"),  # BOM：Excel 直开中文不乱码
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="workai-{table}-{stamp}.csv"'},
        )
    return StreamingResponse(
        transfer_service.export_json_stream(),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="workai-export-{stamp}.json"'},
    )


@router.post("/import", response_model=ApiResponse[ImportOut])
def import_data(
    payload: dict,
    mode: str = Query("merge", pattern="^(merge|overwrite)$"),
    actor: User = Depends(require("backup:create")),
):
    """导入本系统导出的 JSON：按主键 id merge（skip）或 overwrite（整行覆盖）。"""
    return {"data": transfer_service.import_payload(payload, actor=actor, mode=mode), "meta": None}


# ── 危险区（§6.5，仅 super_admin）───────────────────────────────────────
@router.post("/db/reset", response_model=ApiResponse[DbResetOut])
def db_reset(payload: DbResetIn, actor: User = Depends(require("db:reset"))):
    """清空业务数据（保留 users/refresh_tokens/audit_logs/app_settings）。"""
    return {"data": danger_service.db_reset(payload.confirm, actor=actor), "meta": None}


@router.post("/secret/rotate", response_model=ApiResponse[SecretRotateOut])
def rotate_secret(actor: User = Depends(require("secret:rotate"))):
    """轮换 JWT 密钥：全部会话失效，所有端需重新登录。"""
    return {
        "data": danger_service.rotate_secret(actor_id=actor.id, actor_name=actor.username),
        "meta": None,
    }


@router.get("/registration", response_model=ApiResponse[RegistrationOut])
def get_registration(actor: User = Depends(require("settings:read"))):
    """注册开关当前值。"""
    return {"data": {"registration_enabled": danger_service.registration_enabled()}, "meta": None}


@router.post("/registration/toggle", response_model=ApiResponse[RegistrationOut])
def toggle_registration(
    payload: RegistrationToggleIn,
    actor: User = Depends(require("registration:toggle")),
):
    """注册开关（默认关闭）。"""
    return {
        "data": danger_service.toggle_registration(
            payload.enabled, actor_id=actor.id, actor_name=actor.username
        ),
        "meta": None,
    }


# ── 组管理（§6.6）───────────────────────────────────────────────────────
@router.get("/groups", response_model=ApiResponse[List[GroupOut]])
def list_groups(actor: User = Depends(require("group:manage"))):
    """组列表（含成员清单与组长名）。"""
    return {"data": group_service.list_groups(), "meta": None}


@router.post("/groups", status_code=201, response_model=ApiResponse[GroupWrapOut])
def create_group(payload: GroupCreateIn, actor: User = Depends(require("group:manage"))):
    """建组（§8.2：允许先把组落库、再 PATCH 互绑组长，避免循环依赖）。"""
    return {
        "data": group_service.create_group(
            actor,
            name=payload.name,
            code=payload.code,
            description=payload.description,
            leader_id=payload.leader_id,
        ),
        "meta": None,
    }


@router.patch("/groups/{group_id}", response_model=ApiResponse[GroupWrapOut])
def update_group(
    group_id: int,
    payload: GroupPatchIn,
    actor: User = Depends(require("group:manage")),
):
    """改组：只改显式提供的字段（exclude_unset）；leader_id 传 null = 清空组长。"""
    fields = payload.model_dump(exclude_unset=True)
    return {"data": group_service.update_group(actor, group_id, **fields), "meta": None}


@router.put("/groups/{group_id}/members", response_model=ApiResponse[GroupWrapOut])
def set_group_members(
    group_id: int,
    payload: GroupMembersIn,
    actor: User = Depends(require("group:manage")),
):
    """全量替换组成员（多退少补）。"""
    return {
        "data": group_service.set_members(actor, group_id, payload.user_ids),
        "meta": None,
    }


# ── 审计查看（§6.6）─────────────────────────────────────────────────────
@router.get("/audit", response_model=ApiResponse[AuditPageOut])
def list_audit(
    action: Optional[str] = Query(None),
    actor_q: Optional[str] = Query(None, alias="actor"),
    result: Optional[str] = Query(None, pattern="^(ok|denied|error)$"),
    date_from: Optional[str] = Query(None, alias="from"),
    date_to: Optional[str] = Query(None, alias="to"),
    cursor: Optional[str] = Query(None),
    page_size: int = Query(50, ge=1, le=200),
    user: User = Depends(require("audit:read")),
):
    """审计日志（倒序 + 游标翻页）：action 前缀、actor 模糊、result 精确、from/to 本地日。"""
    page = audit_query.list_audit_logs(
        action=action,
        actor=actor_q,
        result=result,
        date_from=date_from,
        date_to=date_to,
        cursor=decode_cursor(cursor),
        page_size=page_size,
    )
    return {
        "data": {
            "items": page["items"],
            "total": page["total"],
            "next_cursor": encode_cursor(page["next_cursor"]),
            "page_size": page["page_size"],
        },
        "meta": None,
    }