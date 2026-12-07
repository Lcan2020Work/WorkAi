"""搜索域 schema（M2-D，信息管理 §六）。"""

from typing import Dict, List

from pydantic import BaseModel, Field


class SearchHit(BaseModel):
    entity: str
    id: int
    title: str
    snippet: str = ""


class SearchGroup(BaseModel):
    total: int = 0
    items: List[SearchHit] = Field(default_factory=list)


class SearchResultOut(BaseModel):
    q: str
    groups: Dict[str, SearchGroup] = Field(default_factory=dict)


class ReindexResult(BaseModel):
    counts: Dict[str, int] = Field(default_factory=dict)