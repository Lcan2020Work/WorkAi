"""文件域仓储（M2-C）：`file_roots` 白名单副本 + `file_nodes` 派生索引。

与信息域三表刻意分开（不继承 InfoRepository）——两者的语义与三表不同：
- `file_roots` 是**跨端展示副本**（执行层真源在 Electron 主进程，D-15）：登记是
  upsert 语义（同 path 软删行复活），本层不做 patch/version 暴露，也不进同步协议；
- `file_nodes` 是**派生缓存**（D-20）：无版本/软删，批量 upsert + 全量 diff 删除，
  可从文件系统重建——与 `time_entries` 不进 change_log 是同一条纪律。

契约见 docs/10-ARCHITECTURE/LOCAL-BRIDGE.md §四/§七。
"""

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.db.models import FileNode, FileRoot
from app.db.models.base import now_utc

# SQLite 单语句变量上限 999（PG 更高）；IN 查询分段，留余量给同语句其它谓词
_IN_CHUNK = 400


class FileRootRepository:
    """白名单根副本。列表/单取按 owner 过滤；登记幂等按 (owner_id, path) 查重。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def list_all(self, owner_ids: Optional[Sequence[int]] = None) -> List[FileRoot]:
        """owner_ids=None 不做归属过滤（all 范围）；空列表恒假（绝不退化成不过滤）。"""
        stmt = select(FileRoot).where(FileRoot.deleted_at.is_(None))
        if owner_ids is not None:
            ids = [int(i) for i in owner_ids]
            if not ids:
                return []
            stmt = stmt.where(FileRoot.owner_id.in_(ids))
        return list(self._session.execute(stmt.order_by(FileRoot.id.asc())).scalars().all())

    def get(self, root_id: int) -> Optional[FileRoot]:
        stmt = select(FileRoot).where(FileRoot.id == root_id, FileRoot.deleted_at.is_(None))
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_path(
        self, owner_id: Optional[int], path: str, *, include_deleted: bool = False
    ) -> Optional[FileRoot]:
        """按 (owner, path) 取最新一行；include_deleted 时用于找回软删行复活。"""
        stmt = select(FileRoot).where(FileRoot.owner_id == owner_id, FileRoot.path == path)
        if not include_deleted:
            stmt = stmt.where(FileRoot.deleted_at.is_(None))
        stmt = stmt.order_by(FileRoot.id.desc())
        return self._session.execute(stmt).scalars().first()

    def create(self, owner_id: Optional[int], *, label: str, path: str, realpath: str) -> FileRoot:
        row = FileRoot(owner_id=owner_id, label=label, path=path, realpath=realpath, status="active")
        self._session.add(row)
        self._session.flush()
        return row

    def revive(self, row: FileRoot, *, label: str, realpath: str) -> None:
        """软删行复活（部分唯一索引只约束 active 行，复活不撞唯一键）。"""
        row.deleted_at = None
        row.status = "active"
        row.label = label
        row.realpath = realpath
        self._session.flush()

    def soft_delete(self, row: FileRoot) -> None:
        row.deleted_at = now_utc()
        self._session.flush()

    def touch_scan(self, row: FileRoot, when: datetime) -> None:
        row.last_scan_at = when
        self._session.flush()


class FileNodeRepository:
    """文件名索引（派生数据）：批量插入 + 变更回写 + diff 删除 + 计数。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def existing_map(self, root_id: int, rel_paths: Iterable[str]) -> Dict[str, FileNode]:
        """本批 rel_path 对应现存行（去重后分段 IN，避 SQLite 变量上限）。"""
        paths = list(dict.fromkeys(rel_paths))
        found: Dict[str, FileNode] = {}
        for start in range(0, len(paths), _IN_CHUNK):
            chunk = paths[start : start + _IN_CHUNK]
            stmt = select(FileNode).where(FileNode.root_id == root_id, FileNode.rel_path.in_(chunk))
            for node in self._session.execute(stmt).scalars():
                found[node.rel_path] = node
        return found

    def insert_many(self, rows: List[Dict[str, Any]]) -> None:
        if rows:
            self._session.execute(insert(FileNode), rows)
            self._session.flush()

    def delete_before(self, root_id: int, when: datetime) -> int:
        """全量 diff：本次扫描未出现的行（indexed_at 停在上轮）删除。"""
        result = self._session.execute(
            delete(FileNode).where(FileNode.root_id == root_id, FileNode.indexed_at < when)
        )
        self._session.flush()
        return int(result.rowcount or 0)

    def delete_paths(self, root_id: int, rel_paths: Sequence[str]) -> int:
        """增量删除（TD-33）：只删显式清单内的行（去重后分段 IN，避 SQLite 变量上限）。"""
        paths = list(dict.fromkeys(rel_paths))
        deleted = 0
        for start in range(0, len(paths), _IN_CHUNK):
            chunk = paths[start : start + _IN_CHUNK]
            result = self._session.execute(
                delete(FileNode).where(FileNode.root_id == root_id, FileNode.rel_path.in_(chunk))
            )
            deleted += int(result.rowcount or 0)
        self._session.flush()
        return deleted

    def purge_by_root(self, root_id: int) -> int:
        """删除根时物理清理派生索引（CASCADE 语义，D-20）。"""
        result = self._session.execute(delete(FileNode).where(FileNode.root_id == root_id))
        self._session.flush()
        return int(result.rowcount or 0)

    def counts_by_root(self, root_ids: Sequence[int]) -> Dict[int, int]:
        ids = [int(i) for i in root_ids]
        if not ids:
            return {}
        stmt = (
            select(FileNode.root_id, func.count()).where(FileNode.root_id.in_(ids)).group_by(FileNode.root_id)
        )
        return {int(row[0]): int(row[1]) for row in self._session.execute(stmt)}

    def count(self, root_id: int) -> int:
        stmt = select(func.count()).select_from(FileNode).where(FileNode.root_id == root_id)
        return int(self._session.execute(stmt).scalar_one() or 0)
