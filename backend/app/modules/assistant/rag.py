"""RAG 检索（M4b-A，AI助手与数据管理 §4.4 / D-31）：FTS5 复用，不引向量库。

检索源与隐私边界（§4.4 原文）：
- `document`：本人**全部**（含草稿）+ 他人**已发布**（published 匿名可读，不扩大可见面）；
- `experience`：仅本人；
- 他人 private / 未发布文档**永不进检索**——索引命中后必须回实体表二次过滤
  （search_index 不含 status，不能只信索引）。
"""

from typing import Any, Dict, List, Tuple

from sqlalchemy import text

from app.core.errors import ValidationError
from app.db.models import Document, Experience
from app.db.uow import UnitOfWork
from app.services.search_service import _match_expr

TOP_N = 8
CONTEXT_BUDGET = 2000  # 注入上下文字数上限（§4.4）
SNIPPET_CHARS = 300  # 单条片段截断
CANDIDATE_MULTIPLIER = 4  # 索引侧多取候选，隐私过滤后再截 top_n


def retrieve(
    uow: UnitOfWork,
    user: Any,
    query: str,
    *,
    top_n: int = TOP_N,
    budget: int = CONTEXT_BUDGET,
) -> Tuple[str, List[Dict[str, Any]]]:
    """返回 (上下文文本, refs)。无命中返回 ("", [])——调用方明示「未命中知识库」。"""
    try:
        expr = _match_expr(query)
    except ValidationError:
        return "", []
    owner_id = int(user.id)
    hits = uow.session.execute(
        text(
            "SELECT entity, entity_id, bm25(search_index) AS score FROM search_index "
            "WHERE search_index MATCH :expr "
            "AND ((entity = 'experience' AND owner_id = :me) OR entity = 'document') "
            "ORDER BY score LIMIT :lim"
        ),
        {"expr": expr, "me": str(owner_id), "lim": top_n * CANDIDATE_MULTIPLIER},
    ).fetchall()

    lines: List[str] = []
    refs: List[Dict[str, Any]] = []
    used = 0
    for entity, entity_id, score in hits:
        payload = _hydrate(uow, owner_id, str(entity), int(entity_id))
        if payload is None:
            continue
        label, item_id, title, body = payload
        snippet = (body or "").strip().replace("\n", " ")[:SNIPPET_CHARS]
        line = f"- [{label}] {title}：{snippet or '（空正文）'}"
        if used + len(line) > budget:
            break
        lines.append(line)
        used += len(line)
        refs.append({"type": label, "id": item_id, "title": title, "score": round(float(score), 4)})
        if len(refs) >= top_n:
            break

    if not refs:
        return "", []
    return "【知识库检索片段】\n" + "\n".join(lines), refs


def _hydrate(
    uow: UnitOfWork, owner_id: int, entity: str, entity_id: int
) -> Tuple[str, int, str, str] | None:
    """索引命中 → 实体原文（含隐私过滤）；返回 (label, id, title, body)。"""
    if entity == "document":
        row: Any = uow.session.get(Document, entity_id)
        if row is None or row.deleted_at is not None:
            return None
        if row.owner_id != owner_id and row.status != "published":
            # 他人未发布 / 已归档文档：即使被索引命中也不得进上下文
            return None
        return "文", int(row.id), row.title or "", row.body or ""
    if entity == "experience":
        row = uow.session.get(Experience, entity_id)
        if row is None or row.deleted_at is not None or row.owner_id != owner_id:
            return None
        return "经验", int(row.id), row.title or "", row.body or ""
    return None