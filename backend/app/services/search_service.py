"""全局搜索（FTS5）：写入钩子 + 检索 + 全量重建（信息管理 §六）。

`search_index` 虚拟表由 0007 迁移以 raw SQL 建立（FTS5 不受 SQLAlchemy 管理），
本模块是它**唯一**的读写方。

分词口径：unicode61 对连续汉字不切词（整段一个 token，「任务」搜不到「完成任务」），
所以写入时把 CJK 逐字空格化，查询侧同一变换 + **短语匹配**（相邻 token 必须连续），
中英文混排按空白分段、段间 AND。展示文本从实体表回取而不用 `highlight()`——它的
输出带分词空格，直接展示会变成「完 成 任 务」。

派生数据纪律（D-20）：不进 change_log、不进同步协议；删除走物理 DELETE。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import text

from app.core.errors import ValidationError
from app.db.models import Capture, Document, Experience, FileNode, Material, Review, Task
from app.db.uow import UnitOfWork

logger = logging.getLogger(__name__)

# M3-A 扩 review / document / experience（知识库与度量 §九）
ENTITIES = ("task", "capture", "material", "file", "review", "document", "experience")
_PER_GROUP = 10
_MAX_INDEX_CHARS = 4000
_CJK = re.compile(r"([\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])")
_MODELS = {
    "task": Task,
    "capture": Capture,
    "material": Material,
    "file": FileNode,
    "review": Review,
    "document": Document,
    "experience": Experience,
}


def _segment(value: Any) -> str:
    """CJK 逐字空格化（unicode61 分词前提），其余字符原样保留。"""
    return _CJK.sub(r" \1 ", str(value or "")).strip()


def _match_expr(query: str) -> str:
    """用户输入 → FTS5 MATCH 表达式：空白分段、段内逐字短语、段间 AND。

    短语内双引号转义为 `""`，用户输入的 `*`/`(`/`OR` 等语法字符全部按字面量处理。
    """
    parts: List[str] = []
    for chunk in str(query or "").split():
        tokens = _segment(chunk).split()
        if tokens:
            parts.append('"' + " ".join(tokens).replace('"', '""') + '"')
    if not parts:
        raise ValidationError("请输入搜索关键词", code="SEARCH_QUERY_REQUIRED")
    return " AND ".join(parts)


def _row_fields(entity: str, row: Any) -> tuple:
    """实体 → (title, body) 索引文本（范围见信息管理 §6.1）。"""
    if entity == "task":
        return row.title or "", row.detail or ""
    if entity == "capture":
        content = row.content or ""
        first_line = content.splitlines()[0] if content else ""
        return first_line[:300], content
    if entity == "material":
        # TD-36：tags 已并入关联表，作为正文的补充参与索引（与 experience/document 同口径）
        base = row.body or row.url or row.rel_path or ""
        return row.title or "", " ".join([base, *(row.tags or [])]).strip()
    if entity == "review":
        # 复盘：标题用「档位 + 周期」，正文用四栏 + 成稿（private 语义由查询侧 owner 过滤保障）
        sections = row.sections or {}
        body = " ".join(str(v or "") for v in sections.values())
        body = (body + " " + (row.content or "")).strip()
        return f"{row.kind} {row.period_start}", body
    if entity == "document":
        return row.title or "", " ".join([row.body or "", *(row.tags or [])]).strip()
    if entity == "experience":
        return row.title or "", " ".join([row.body or "", *(row.tags or [])]).strip()
    return row.name or "", row.rel_path or ""  # file node：文件名 + 相对路径


def _delete_row(uow: UnitOfWork, entity: str, entity_id: int) -> None:
    uow.session.execute(
        text("DELETE FROM search_index WHERE entity = :entity AND entity_id = :eid"),
        {"entity": entity, "eid": str(entity_id)},
    )


def _insert_rows(uow: UnitOfWork, rows: Sequence[Sequence[Any]]) -> None:
    """批量插入：rows = [(entity, entity_id, owner_id, title, body), ...]。"""
    if not rows:
        return
    uow.session.execute(
        text(
            "INSERT INTO search_index(entity, entity_id, owner_id, title, body) "
            "VALUES (:entity, :eid, :owner, :title, :body)"
        ),
        [
            {
                "entity": entity,
                "eid": str(entity_id),
                "owner": "" if owner_id is None else str(owner_id),
                "title": _segment(title)[:300],
                "body": _segment(body)[:_MAX_INDEX_CHARS],
            }
            for entity, entity_id, owner_id, title, body in rows
        ],
    )


def index_row(uow: UnitOfWork, entity: str, row: Any) -> None:
    """写服务钩子：一条实体同步进索引（先删后插，幂等；与业务同事务提交）。"""
    if entity not in _MODELS:
        return
    title, body = _row_fields(entity, row)
    _delete_row(uow, entity, row.id)
    _insert_rows(uow, [(entity, row.id, getattr(row, "owner_id", None), title, body)])


def drop_row(uow: UnitOfWork, entity: str, entity_id: int) -> None:
    """删除钩子：实体软删/物理删后清索引（残缺索引会变成幽灵结果）。"""
    if entity not in _MODELS:
        return
    _delete_row(uow, entity, entity_id)


def reindex_all(uow: UnitOfWork) -> Dict[str, int]:
    """全量重建（幂等兜底）：清空后从七张实体表重灌，返回各域条数。"""
    uow.session.execute(text("DELETE FROM search_index"))
    counts: Dict[str, int] = {}
    for entity in ENTITIES:
        model = _MODELS[entity]
        rows = uow.session.query(model).all()
        live = [r for r in rows if getattr(r, "deleted_at", None) is None]
        _insert_rows(uow, [(entity, r.id, r.owner_id, *_row_fields(entity, r)) for r in live])
        counts[entity] = len(live)
    logger.info("search_index 全量重建完成：%s", counts)
    return counts


def reindex_files(uow: UnitOfWork) -> int:
    """文件域整根重建（扫描 final / 删根后调用）：file_nodes 是派生表，全量重灌最稳。"""
    uow.session.execute(text("DELETE FROM search_index WHERE entity = 'file'"))
    rows = uow.session.query(FileNode).all()
    _insert_rows(uow, [("file", r.id, r.owner_id, r.name or "", r.rel_path or "") for r in rows])
    return len(rows)


def audit(uow: UnitOfWork) -> Dict[str, Dict[str, Any]]:
    """只读对账（TD-35）：七实体 live id 集合 vs `search_index`，返回各域差异。

    missing = 实体在而索引缺（搜索丢结果，如直写库绕过服务层）；
    orphan  = 索引在而实体已删/不存在（幽灵结果，如漏调 drop_row 的旧数据）；
    malformed = entity_id 无法解析为整数的脏行。

    表名与软删列从模型推导、不另维护映射表——`experience` 是单数表名、
    `file_nodes` 无 `deleted_at`，这两个特例都由推导吸收（与 reindex_all 同口径）。
    """
    report: Dict[str, Dict[str, Any]] = {}
    for entity in ENTITIES:
        model = _MODELS[entity]
        table = model.__tablename__
        where = " WHERE deleted_at IS NULL" if "deleted_at" in model.__table__.columns else ""
        # 表名来自模型元数据而非用户输入，f-string 拼入安全
        expected = {int(r[0]) for r in uow.session.execute(text(f"SELECT id FROM {table}{where}"))}
        actual: set = set()
        malformed: List[Any] = []
        rows = uow.session.execute(
            text("SELECT entity_id FROM search_index WHERE entity = :entity"),
            {"entity": entity},
        )
        for (raw_id,) in rows:
            try:
                actual.add(int(raw_id))
            except (TypeError, ValueError):
                malformed.append(raw_id)
        report[entity] = {
            "expected": len(expected),
            "actual": len(actual) + len(malformed),
            "missing": sorted(expected - actual),
            "orphan": sorted(actual - expected),
            "malformed": malformed,
        }
    return report


def has_drift(report: Dict[str, Dict[str, Any]]) -> bool:
    """对账报告是否存在任一差异域（闸门退出码与测试共用同一判定）。"""
    return any(r["missing"] or r["orphan"] or r["malformed"] for r in report.values())


def _hydrate(uow: UnitOfWork, entity: str, ids: List[int]) -> List[dict]:
    """按命中 id 回取实体原文（软删行跳过），组装展示项。"""
    items: List[dict] = []
    model = _MODELS[entity]
    for entity_id in ids:
        row = uow.session.get(model, entity_id)
        if row is None or getattr(row, "deleted_at", None) is not None:
            continue
        title, snippet = _row_fields(entity, row)
        items.append(
            {
                "entity": entity,
                "id": row.id,
                "title": (title or snippet)[:120],
                "snippet": (snippet or "")[:200],
            }
        )
    return items


def search(
    uow: UnitOfWork,
    query: str,
    *,
    types: Optional[Iterable[str]] = None,
    scope: Optional[Sequence[int]] = None,
    per_group: int = _PER_GROUP,
) -> Dict[str, Any]:
    """分组检索：每组 top N + 总数；`scope` 为数据范围 owner 集合（None=全员）。"""
    expr = _match_expr(query)
    wanted = [t for t in (types or ENTITIES) if t in _MODELS]
    if not wanted:
        wanted = list(ENTITIES)

    owner_sql = ""
    params: Dict[str, Any] = {"expr": expr}
    if scope is not None:
        ids = [str(int(i)) for i in scope]
        if not ids:
            return {"q": query, "groups": {t: {"total": 0, "items": []} for t in wanted}}
        keys = ", ".join(f":o{i}" for i in range(len(ids)))
        owner_sql = f" AND owner_id IN ({keys})"
        params.update({f"o{i}": owner for i, owner in enumerate(ids)})

    groups: Dict[str, Any] = {}
    for entity in wanted:
        total = (
            uow.session.execute(
                text(
                    "SELECT COUNT(*) FROM search_index "
                    f"WHERE search_index MATCH :expr AND entity = :entity{owner_sql}"
                ),
                {**params, "entity": entity},
            ).scalar()
            or 0
        )
        items: List[dict] = []
        if total:
            hits = uow.session.execute(
                text(
                    "SELECT entity_id FROM search_index "
                    f"WHERE search_index MATCH :expr AND entity = :entity{owner_sql} "
                    "ORDER BY bm25(search_index) LIMIT :lim"
                ),
                {**params, "entity": entity, "lim": per_group},
            ).fetchall()
            items = _hydrate(uow, entity, [int(h[0]) for h in hits])
        groups[entity] = {"total": total, "items": items}
    return {"q": query, "groups": groups}