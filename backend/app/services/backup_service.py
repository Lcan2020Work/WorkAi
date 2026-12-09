"""备份与恢复（AI助手与数据管理 §6.1/6.2，D-32）。

三条纪律：
1) 备份永远走 sqlite3 Backup API：WAL 模式下裸拷主文件会丢「已提交但未 checkpoint」
   的事务；backup API 产出的是自洽快照。
2) 每个备份配一份 `<name>.sha256.json` 清单（sha256 / size / app_version /
   alembic_head / created_at）：恢复前必须校验——缺清单或校验和不符一律拒绝。
3) 恢复是两段式：prepare（校验 + 落 `<db>.restore-pending`）→ 重启后启动钩子
   apply（先备份现库 → 断开连接池 → 替换 → 完整性复检 → 审计；失败自动回退，
   pending 保留供排查）。替换活库必须重启：SQLite 文件被连接池占用（Windows
   上还会直接锁文件）。
"""

import hashlib
import json
import logging
import re
import shutil
import sqlite3
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.core.config import BACKEND_ROOT, get_settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.services import audit

logger = logging.getLogger("workai.backup")

MANIFEST_SUFFIX = ".sha256.json"
# 系统备份命名（保留策略只修剪这一族）；pre-restore / pre-0009 等手工前缀不受影响
BACKUP_NAME_RE = re.compile(r"^workai-\d{8}-\d{6}(-\d+)?\.db$")
# 恢复入参白名单：只允许无路径分隔符、无空格的 .db 文件名，防目录穿越
_RESTORE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.db$")


def _backup_dir() -> Path:
    path = get_settings().backup_abspath
    path.mkdir(parents=True, exist_ok=True)
    return path


def _db_path() -> Path:
    return get_settings().sqlite_abspath


def pending_path() -> Path:
    """重启后待应用的恢复文件：与主库同目录（同盘 copy 原子性最好的落点）。"""
    db = _db_path()
    return db.with_name(db.name + ".restore-pending")


def _pending_meta_path() -> Path:
    pending = pending_path()
    return pending.with_name(pending.name + ".meta.json")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_manifest(path: Path) -> Optional[dict]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _db_alembic_head(db_file: Path) -> Optional[str]:
    """从 .db 文件里读 alembic 版本；表不存在（测试库不走 alembic / 极老备份）返回 None。"""
    try:
        conn = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro&immutable=1", uri=True)
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            return row[0] if row else None
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def code_alembic_head() -> Optional[str]:
    """代码侧迁移 head；脚本目录缺失 / alembic 异常时返回 None（校验降级放行）。"""
    try:
        from alembic.script import ScriptDirectory

        script = ScriptDirectory(str(BACKEND_ROOT / "app" / "db" / "migrations"))
        return script.get_current_head()
    except Exception:  # noqa: BLE001 —— 版本校验是保险丝而非业务逻辑，失败不挡恢复
        return None


def _leading_version(num: Optional[str]) -> Optional[int]:
    match = re.match(r"(\d+)", num or "")
    return int(match.group(1)) if match else None


def _is_newer_than_code(backup_head: Optional[str]) -> bool:
    """备份版本是否高于当前代码。任一版本不可解析（None）时一律放行。"""
    backup_num = _leading_version(backup_head)
    code_num = _leading_version(code_alembic_head())
    if backup_num is None or code_num is None:
        return False
    return backup_num > code_num


def _write_backup(target: Path) -> None:
    """sqlite3 Backup API：自洽快照，不依赖 WAL 已 checkpoint。"""
    source = _db_path()
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _write_manifest(db_file: Path, *, alembic_head: Optional[str]) -> dict:
    manifest = {
        "sha256": _sha256_file(db_file),
        "size": db_file.stat().st_size,
        "app_version": get_settings().app_version,
        "alembic_head": alembic_head,
        "created_at": _now_iso(),
    }
    manifest_path = db_file.with_name(db_file.name + MANIFEST_SUFFIX)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def _backup_entry(file: Path) -> dict:
    manifest = _read_manifest(file.with_name(file.name + MANIFEST_SUFFIX))
    stat = file.stat()
    return {
        "name": file.name,
        "size": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
        "created_at": (manifest or {}).get("created_at"),
        "sha256": (manifest or {}).get("sha256"),
        "app_version": (manifest or {}).get("app_version"),
        "alembic_head": (manifest or {}).get("alembic_head"),
        "has_manifest": manifest is not None,
    }


def list_backups() -> list[dict]:
    """备份目录倒序列表（新在前）；无清单的手工备份也展示，但标记不可恢复。"""
    directory = _backup_dir()
    items = [_backup_entry(file) for file in directory.glob("*.db") if file.is_file()]
    items.sort(key=lambda item: item["name"], reverse=True)
    return items


def prune_backups(
    keep: Optional[int] = None,
    *,
    actor_id: Optional[int] = None,
    actor_name: Optional[str] = None,
) -> list[str]:
    """按保留策略删最旧的系统备份（只动 workai-* 族），返回被删文件名。"""
    limit = keep if keep is not None else get_settings().backup_keep_daily
    directory = _backup_dir()
    candidates = sorted(
        (file.name for file in directory.glob("workai-*.db") if BACKUP_NAME_RE.match(file.name)),
        reverse=True,
    )
    removed = []
    for name in candidates[max(limit, 1):]:
        try:
            (directory / name).unlink(missing_ok=True)
            (directory / (name + MANIFEST_SUFFIX)).unlink(missing_ok=True)
            removed.append(name)
        except OSError:
            logger.warning("旧备份删除失败：%s", name)
    if removed:
        audit.record(
            "backup.prune",
            actor_id=actor_id,
            actor_name=actor_name,
            target_type="backup",
            target_id=str(len(removed)),
            detail="removed=" + ",".join(removed[:10]),
        )
    return removed


def create_backup(
    *,
    prefix: str = "workai",
    actor_id: Optional[int] = None,
    actor_name: Optional[str] = None,
    notify: bool = True,
    prune: bool = True,
) -> dict:
    """生成一份快照 + 清单；`notify` 控制 backup.create 审计（pre-restore 内部调用时为 False）。"""
    if not _db_path().is_file():
        raise ConflictError("当前数据库文件不存在，无法备份")
    directory = _backup_dir()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{prefix}-{stamp}.db"
    target = directory / name
    seq = 1
    while target.exists():  # 同一秒内连点两次：追加序号，绝不覆盖已有备份
        seq += 1
        name = f"{prefix}-{stamp}-{seq}.db"
        target = directory / name
    _write_backup(target)
    head = _db_alembic_head(target)
    manifest = _write_manifest(target, alembic_head=head)
    if notify:
        audit.record(
            "backup.create",
            actor_id=actor_id,
            actor_name=actor_name,
            target_type="backup",
            target_id=name,
            detail=f"size={manifest['size']} head={head or '-'}",
        )
    if prune:
        prune_backups(actor_id=actor_id, actor_name=actor_name)
    return _backup_entry(target)


def _verify_snapshot(db_file: Path) -> None:
    try:
        conn = sqlite3.connect(f"file:{db_file.as_posix()}?mode=ro&immutable=1", uri=True)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise ConflictError(f"备份文件无法打开：{exc}") from None
    if not result or result[0] != "ok":
        raise ConflictError("备份文件未通过完整性检查（quick_check）")


def prepare_restore(
    name: str,
    *,
    actor_id: Optional[int] = None,
    actor_name: Optional[str] = None,
) -> dict:
    """第一段：校验备份并把副本落成 pending；重启后由 apply_pending_restore 应用。"""
    raw = (name or "").strip()
    if not _RESTORE_NAME_RE.match(raw):
        raise ValidationError("备份文件名不合法")
    directory = _backup_dir().resolve()
    source = (directory / raw).resolve()
    if source.parent != directory or not source.is_file():
        raise NotFoundError("备份不存在")
    manifest = _read_manifest(source.with_name(source.name + MANIFEST_SUFFIX))
    if manifest is None:
        raise ConflictError("该备份缺少 SHA256 清单（非系统生成），不允许恢复")
    actual = _sha256_file(source)
    if not manifest.get("sha256") or manifest["sha256"] != actual:
        raise ConflictError("备份校验和不匹配：文件已损坏或被篡改")
    _verify_snapshot(source)
    backup_head = _db_alembic_head(source)
    if _is_newer_than_code(backup_head):
        raise ConflictError(
            f"备份迁移版本 {backup_head} 高于当前程序版本，请先升级程序再恢复"
        )
    pending = pending_path()
    pending.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, pending)
    meta = {
        "name": raw,
        "sha256": actual,
        "alembic_head": backup_head,
        "requested_at": _now_iso(),
        "actor_id": actor_id,
        "actor_name": actor_name,
    }
    _pending_meta_path().write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    audit.record(
        "backup.restore",
        actor_id=actor_id,
        actor_name=actor_name,
        target_type="backup",
        target_id=raw,
        detail=f"stage=pending head={backup_head or '-'}",
    )
    return {"pending": True, "restart_required": True, "name": raw, "alembic_head": backup_head}


def pending_restore_info() -> Optional[dict]:
    """存在待应用恢复时返回其 meta（列表页展示「重启后生效」横幅）。"""
    if not pending_path().is_file():
        return None
    meta = _read_manifest(_pending_meta_path()) or {}
    meta["size"] = pending_path().stat().st_size
    return meta


def _pre_restore_backup() -> tuple[Optional[str], bool]:
    """替换前把现库再备份一份（pre-restore-*）。失败不阻断恢复本身。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"pre-restore-{stamp}.db"
    target = _backup_dir() / name
    try:
        _write_backup(target)
        _write_manifest(target, alembic_head=_db_alembic_head(target))
        return name, True
    except Exception:  # noqa: BLE001 —— 目标是把坏库换掉，前置备份失败只能记日志继续
        logger.exception("恢复前备份失败，将继续执行恢复")
        return name, False


def _quick_check(db_file: Path) -> None:
    conn = sqlite3.connect(str(db_file))
    try:
        result = conn.execute("PRAGMA quick_check").fetchone()
    finally:
        conn.close()
    if not result or result[0] != "ok":
        raise RuntimeError("替换后的数据库未通过完整性检查（quick_check）")


def apply_pending_restore() -> dict:
    """第二段（启动钩子）：应用 pending 恢复。任何失败都回退且不抛异常——启动优先。"""
    from app.db.engine import dispose_engine

    pending = pending_path()
    if not pending.is_file():
        return {"applied": False, "reason": "no_pending"}
    meta = _read_manifest(_pending_meta_path()) or {}
    actor_id = meta.get("actor_id")
    actor_name = meta.get("actor_name")
    target_name = meta.get("name")
    db = _db_path()
    db.parent.mkdir(parents=True, exist_ok=True)

    pre_name, pre_ok = _pre_restore_backup()
    dispose_engine()
    for suffix in ("-wal", "-shm"):
        with suppress(OSError):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
    try:
        shutil.copyfile(pending, db)
        _quick_check(db)
    except Exception as exc:  # noqa: BLE001 —— 回退路径必须走完再返回
        logger.exception("恢复应用失败，开始回退")
        rollback_error = None
        if pre_ok:
            try:
                dispose_engine()
                shutil.copyfile(_backup_dir() / pre_name, db)
                _quick_check(db)
            except Exception as rollback_exc:  # noqa: BLE001
                rollback_error = str(rollback_exc)
                logger.exception("回退 pre-restore 备份也失败，库文件状态未知")
        audit.record(
            "backup.restore.applied",
            result="error",
            actor_id=actor_id,
            actor_name=actor_name,
            target_type="backup",
            target_id=target_name,
            detail=f"error={exc} rollback={rollback_error or 'ok'} pre={pre_name}",
        )
        return {"applied": False, "error": str(exc), "pre_restore_backup": pre_name}
    # 成功：清 pending（保留 pre-restore 供下次核对），审计写入恢复后的新库
    with suppress(OSError):
        pending.unlink(missing_ok=True)
    with suppress(OSError):
        _pending_meta_path().unlink(missing_ok=True)
    audit.record(
        "backup.restore.applied",
        actor_id=actor_id,
        actor_name=actor_name,
        target_type="backup",
        target_id=target_name,
        detail=f"pre={pre_name} pre_ok={pre_ok}",
    )
    logger.info("已应用待恢复备份：%s（pre-restore=%s）", target_name, pre_name)
    return {"applied": True, "name": target_name, "pre_restore_backup": pre_name}


def storage_stats() -> dict:
    """GET /admin/storage：库体积、各表行数（含 FTS 索引）、备份目录占用。"""
    db = _db_path()
    stats = {
        "database": {
            "file": db.name,
            "size": db.stat().st_size if db.exists() else 0,
            "page_count": 0,
            "page_size": 0,
            "wal_size": 0,
        },
        "tables": [],
        "backups": {"count": 0, "total_size": 0},
    }
    wal = db.with_name(db.name + "-wal")
    if wal.exists():
        stats["database"]["wal_size"] = wal.stat().st_size
    if db.exists():
        from app.db.models import Base

        conn = sqlite3.connect(str(db))
        try:
            stats["database"]["page_count"] = conn.execute("PRAGMA page_count").fetchone()[0]
            stats["database"]["page_size"] = conn.execute("PRAGMA page_size").fetchone()[0]
            tables = []
            names = [table.name for table in Base.metadata.sorted_tables] + ["search_index"]
            for table_name in names:
                try:
                    count = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
                except sqlite3.Error:
                    count = -1  # 表尚未建（旧库/索引未补）：前端显示「—」
                tables.append({"name": table_name, "rows": count})
            tables.sort(key=lambda item: item["rows"], reverse=True)
            stats["tables"] = tables
        finally:
            conn.close()
    backups = list_backups()
    stats["backups"] = {
        "count": len(backups),
        "total_size": sum(item["size"] for item in backups),
    }
    return stats