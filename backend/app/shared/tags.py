"""标签清洗与关联表同步（TD-36）：任务域与信息/知识三域共用一套口径。

存储从「逗号分隔字符串列」并轨到 `tags` + 关联表（material_tags / document_tags /
experience_tags，与既有 TaskTag 同构）。本模块是清洗与同步逻辑的唯一实现：

- `clean_tag_names`：脏名清洗 + 去重保序 + 上限 12（与任务域历史口径逐字一致）；
- `split_tag_input`：schema before-validator 用——`"a,b"` 逗号串拆成列表，
  兼容老表单与离线队列里残留的 TD-36 legacy op（升级前入队的 payload 不会 422）；
- `sync_row_tags`：全量覆盖式同步（名称集合未变时短路；变更时清空重连 +
  owner 维度 get-or-create `tags` 表记录）。

契约见 docs/30-PRODUCT/信息管理.md §十（标签统一治理）。
"""

from typing import Any, Iterable, List, Optional, Sequence

from pydantic import field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.work import Tag

TAG_MAX_LEN = 40
TAG_MAX_COUNT = 12


def clean_tag_names(names: Optional[Iterable[Any]]) -> List[str]:
    """脏名清洗：strip + 截断 40 + 去空 + 去重保序 + 上限 12。"""
    cleaned: List[str] = []
    for raw in names or []:
        name = str(raw).strip()[:TAG_MAX_LEN]
        if name and name not in cleaned:
            cleaned.append(name)
    return cleaned[:TAG_MAX_COUNT]


def split_tag_input(raw: Any) -> Any:
    """schema before-validator：逗号串 → 列表；其余形态原样交给后续校验。

    只把 `str` 当 legacy 逗号口径处理——list/tuple/None 不动，标量（如 int）
    保持原样让 pydantic 按字段类型报 422（错误保持显式，不做静默猜测）。
    """
    if isinstance(raw, str):
        return [part for part in raw.split(",") if part.strip()]
    return raw


class TagListCompat:
    """schema mixin：`tags` 字段兼容 TD-36 前的逗号串入参（离线队列残留 op）。

    与 BaseModel 一起继承；`check_fields=False` 允许混入没有 tags 字段的模型
    （如只在本域部分 schema 上挂载时不会被 pydantic 报错）。
    """

    @field_validator("tags", mode="before", check_fields=False)
    @classmethod
    def _split_legacy_tag_input(cls, value: Any) -> Any:
        return split_tag_input(value)


def sync_row_tags(
    session: Session,
    row: Any,
    link_attr: str,
    link_cls: Any,
    fk_attr: str,
    names: Optional[Sequence[str]],
) -> List[str]:
    """全量覆盖式同步某行的标签（与 TaskRepository.sync_tags 同口径）。

    - `link_attr`：实体上的 relationship 名（如 "material_tags"）；
    - `link_cls`：关联表模型（如 MaterialTag）；
    - `fk_attr`：关联表中指向本表的外键列名（如 "material_id"）。
    名称集合未变时直接返回（幂等短路，避免无意义的 DELETE/INSERT 与版本抖动）。
    """
    cleaned = clean_tag_names(names)
    links = getattr(row, link_attr)
    current = {link.tag.name for link in links if link.tag is not None}
    if current == set(cleaned):
        return cleaned

    for link in list(links):
        links.remove(link)
    session.flush()

    for name in cleaned:
        tag = session.execute(
            select(Tag).where(Tag.name == name, Tag.owner_id == row.owner_id)
        ).scalar_one_or_none()
        if tag is None:
            tag = Tag(name=name, owner_id=row.owner_id)
            session.add(tag)
            session.flush()
        links.append(link_cls(**{fk_attr: row.id, "tag_id": tag.id}))
    session.flush()
    return cleaned