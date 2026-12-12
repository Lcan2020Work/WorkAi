"""文件域用例服务（M2-C）：根副本 / 索引提交 / 打开审计。

口径（LOCAL-BRIDGE §三/§四/§七/§八）：
- 本服务管理的是**副本**，不是执行层：登记/移除由 Electron 主进程的系统对话框产生，
  后端只同步存档（D-15）。执行层拦截在 PathGuard，本层只做数据一致性；
- `stale` 判定**读时进行**（os.path.isdir），不改库——Web 形态据此提示「根已失效，
  请重新登记」；主进程副本才是执行真源；
- 索引提交是**增量覆盖**：批内 upsert；`mode=full`（缺省，兼容旧客户端）在 `final`
  批删除本轮未出现的行（全量 diff）；`mode=incremental`（TD-33）只应用显式 `removed`
  删除清单——未提交的行保持不动，删除不漏报由桌面桥的目录 mtime 游标保证；
  `file_nodes` 不进 change_log / 同步协议（D-20）；
- 删除根：索引物理清理（派生数据），资料不删行——清引用 + 归档（用户资产，§三.2），
  这是跨实体动作，级联发生在服务端单事务内，离线形态无此入口（D-19 同纪律）；
- 打开审计 best-effort：独立事务写 `audit_logs(action=fs.open)`，detail 不含完整
  绝对路径与文件内容（§八）。
"""

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models import FileRoot
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.services import audit as audit_service
from app.services import search_service

logger = logging.getLogger("workai.info.files")

_MAX_BATCH = 2000  # 单批索引条目上限（渲染进程按页提交，主进程单页 500 更小）
_AUDIT_OPS = {"open-path", "show-item", "list", "scan", "remove-root"}


def _utc_naive(moment: datetime) -> datetime:
    """aware ISO → naive UTC（与 service._utc_naive 同一条纪律，ADR-011）。"""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _basename(path: str) -> str:
    clean = path.rstrip("\\/")
    return os.path.basename(clean) or clean or path


def serialize_root(row: FileRoot, node_count: int = 0) -> dict:
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "label": row.label,
        "path": row.path,
        "realpath": row.realpath,
        "status": row.status,
        # 读时校验（§四）：根被删除/改名 → stale；库存档不改，重新登记时复活
        "stale": not os.path.isdir(row.path),
        "last_scan_at": row.last_scan_at.isoformat() if row.last_scan_at else None,
        "node_count": node_count,
    }


def _get_root(uow: UnitOfWork, scope: Optional[Sequence[int]], root_id: Any) -> FileRoot:
    """单根取用：不存在与越界一律 404（不向调用方泄露「存在但无权」）。"""
    try:
        rid = int(root_id)
    except (TypeError, ValueError):
        raise NotFoundError("文件根不存在", code="FILE_ROOT_NOT_FOUND") from None
    row = uow.file_roots.get(rid)
    if row is None or (scope is not None and row.owner_id not in [int(i) for i in scope]):
        raise NotFoundError("文件根不存在", code="FILE_ROOT_NOT_FOUND")
    return row


# ── 根副本 ──────────────────────────────────────────────────────────────
def list_roots(uow: UnitOfWork, scope: Optional[Sequence[int]]) -> List[dict]:
    rows = uow.file_roots.list_all(scope)
    counts = uow.file_nodes.counts_by_root([r.id for r in rows])
    return [serialize_root(r, counts.get(r.id, 0)) for r in rows]


def register_root(uow: UnitOfWork, owner_id: Optional[int], body: Dict[str, Any]) -> dict:
    """登记同步（主进程对话框产生路径后调用）。

    幂等语义：同 owner 同 path 的 active 行直接返回（对话框可能重复选同一目录）；
    存在软删行则复活（部分唯一索引只约束 active 行，0007）。
    """
    path = str(body.get("path") or "").strip()
    if not path:
        raise ValidationError("登记目录路径不能为空", code="FILE_ROOT_PATH_REQUIRED")
    realpath = str(body.get("realpath") or "").strip() or path
    label = str(body.get("label") or "").strip() or _basename(path)
    if len(path) > 500 or len(realpath) > 500:
        raise ValidationError("登记路径过长（上限 500 字符）", code="FILE_ROOT_PATH_INVALID")

    existing = uow.file_roots.get_by_path(owner_id, path)
    if existing is not None:
        return serialize_root(existing, uow.file_nodes.count(existing.id))
    deleted = uow.file_roots.get_by_path(owner_id, path, include_deleted=True)
    if deleted is not None:
        uow.file_roots.revive(deleted, label=label, realpath=realpath)
        return serialize_root(deleted, uow.file_nodes.count(deleted.id))
    row = uow.file_roots.create(owner_id, label=label, path=path, realpath=realpath)
    return serialize_root(row, 0)


def delete_root(
    uow: UnitOfWork, actor_id: Optional[int], scope: Optional[Sequence[int]], root_id: Any
) -> None:
    """删除根：索引物理清理 + 资料清引用归档 + 软删根（同事务）。"""
    row = _get_root(uow, scope, root_id)
    # 1) 索引是派生数据：物理清理（D-20：不进 change_log、不进协议，可重建）
    uow.file_nodes.purge_by_root(row.id)
    # 2) 资料是用户资产：不删行，清引用 + 归档（信息管理 §三.2）；变更流留痕给缓存消费
    materials, _, _ = uow.materials.list_page(None, size=10000, file_root_id=row.id)
    for material in materials:
        changed = uow.materials.patch(material, {"file_root_id": None, "status": "archived"})
        if changed:
            uow.changes.record(
                "material",
                material.id,
                "update",
                owner_id=material.owner_id,
                actor_id=actor_id,
                patch=changed,
                version_after=material.version,
            )
    # 3) 软删根（执行层副本由渲染进程经 roots:remove 同步移除，会话内即完成两段写）
    uow.file_roots.soft_delete(row)
    # 4) 文件索引整根重建（file_nodes 已物理删，search_index 不能留幽灵行）
    search_service.reindex_files(uow)


# ── 索引提交（增量覆盖，§七.2）──────────────────────────────────────────
def submit_index(uow: UnitOfWork, scope: Optional[Sequence[int]], body: Dict[str, Any]) -> dict:
    root = _get_root(uow, scope, body.get("root_id"))
    if not os.path.isdir(root.path):
        # 主进程 PathGuard 本应拦在前面；副本侧再拦一次，防止往失效根里堆派生数据
        raise ConflictError("根目录已失效，请重新登记后再扫描", code="ROOT_STALE")

    mode = "incremental" if str(body.get("mode")) == "incremental" else "full"
    raw_entries = body.get("entries") or []
    if len(raw_entries) > _MAX_BATCH:
        raise ValidationError(f"单批索引条目不能超过 {_MAX_BATCH} 条", code="FILE_INDEX_BATCH_TOO_LARGE")
    scan_started_at = body.get("scan_started_at")
    scanned_at = _utc_naive(scan_started_at) if scan_started_at else now_utc()

    # 增量删除清单（TD-33）：与 entries 同一套 rel_path 纪律（非空、无父目录段）
    removed_paths: List[str] = []
    for item in body.get("removed") or []:
        rel_path = str(item or "").strip()
        if not rel_path or ".." in rel_path.replace("\\", "/").split("/"):
            raise ValidationError("removed 的 rel_path 非法", code="FILE_INDEX_ENTRY_INVALID")
        removed_paths.append(rel_path)

    # 批内按 rel_path 去重（防御：同一批重复出现以最后一条为准）
    entries: Dict[str, dict] = {}
    for item in raw_entries:
        rel_path = str(item.get("rel_path") or "").strip()
        name = str(item.get("name") or "").strip()
        if not rel_path or not name:
            raise ValidationError("rel_path / name 不能为空", code="FILE_INDEX_ENTRY_INVALID")
        if ".." in rel_path.replace("\\", "/").split("/"):
            raise ValidationError("rel_path 不允许包含父目录段", code="FILE_INDEX_ENTRY_INVALID")
        mtime = item.get("mtime")
        entries[rel_path] = {
            "rel_path": rel_path,
            "name": name[:255],
            "is_dir": bool(item.get("is_dir")),
            "size": item.get("size"),
            "mtime": _utc_naive(mtime) if mtime else None,
        }

    existing = uow.file_nodes.existing_map(root.id, entries.keys())
    # 先删后 upsert：两清单正常互斥（桥保证），防御性顺序仍以「最终以本轮 entries 为准」
    deleted = uow.file_nodes.delete_paths(root.id, removed_paths) if removed_paths else 0
    to_insert: List[dict] = []
    updated = 0
    for rel_path, entry in entries.items():
        node = existing.get(rel_path)
        if node is None:
            to_insert.append(
                {
                    **entry,
                    "root_id": root.id,
                    "owner_id": root.owner_id,
                    "indexed_at": scanned_at,
                }
            )
            continue
        if (
            node.name != entry["name"]
            or bool(node.is_dir) != entry["is_dir"]
            or node.size != entry["size"]
            or node.mtime != entry["mtime"]
        ):
            node.name = entry["name"]
            node.is_dir = entry["is_dir"]
            node.size = entry["size"]
            node.mtime = entry["mtime"]
            updated += 1
        # 本轮扫到即刷新时间戳——diff 删除以它为界，不变行刷新同样必要
        node.indexed_at = scanned_at
    uow.file_nodes.insert_many(to_insert)

    if body.get("final"):
        if mode == "full":
            # 全量语义：删除本轮未出现的行（incremental 的删除由桥的 removed 清单承担）
            deleted += uow.file_nodes.delete_before(root.id, scanned_at)
        uow.file_roots.touch_scan(root, scanned_at)
        # final 批后整根重建文件索引（5 万行上限，扫描完成时一次性成本可接受）
        search_service.reindex_files(uow)
    return {
        "root_id": root.id,
        "mode": mode,
        "upserted": len(to_insert) + updated,
        "deleted": deleted,
        "total": uow.file_nodes.count(root.id),
        "final": bool(body.get("final")),
    }


# ── 打开审计（§八）──────────────────────────────────────────────────────
def report_audit(actor: Any, body: Dict[str, Any]) -> dict:
    """渲染进程上报桥操作结果；best-effort（audit.record 自带独立事务与异常吞没）。"""
    op = str(body.get("op") or "")
    if op not in _AUDIT_OPS:
        raise ValidationError(f"非法文件操作：{op}", code="FILE_AUDIT_OP_INVALID")
    result = "denied" if str(body.get("result")) == "denied" else "ok"
    detail: Dict[str, Any] = {"op": op}
    if body.get("code"):
        detail["code"] = str(body["code"])[:64]
    if body.get("root_label"):
        detail["root_label"] = str(body["root_label"])[:120]
    if body.get("rel_path"):
        detail["rel_path"] = str(body["rel_path"])[:1000]
    # §八：detail 只记 op/root_label/rel_path，不记完整绝对路径与文件内容
    audit_service.record(
        "fs.open",
        result=result,
        actor_id=getattr(actor, "id", None),
        actor_name=getattr(actor, "username", None),
        target_type="file",
        detail=json.dumps(detail, ensure_ascii=False),
    )
    return {"ok": True}
