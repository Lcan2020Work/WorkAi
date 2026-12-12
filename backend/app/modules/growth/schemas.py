"""复盘与知识域 schema（M3-A）。

PATCH 一律 `exclude_unset`：`{}` 不改任何字段，`{"content": null}` 显式清空。
`kind` 在 patch 中声明只为让服务层显式回 *_KIND_IMMUTABLE（pydantic 默认忽略未声明字段，
不声明的话「改类型」会被静默吞掉且返回 200——信息管理 §三.1 同款教训）。
"""

from datetime import date, datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.common import ApiResponse
from app.shared.tags import TagListCompat

ReviewKind = Literal["daily", "weekly", "monthly"]
# M4b（§5.2）：扩四态；submitted/reviewed 的迁移只走专用路由
# （growth/service.py 的 REVIEW_STATUS_ROUTE_REQUIRED 守卫拦截普通 PATCH）
ReviewStatus = Literal["draft", "final", "submitted", "reviewed"]
ReviewVisibility = Literal["private", "team"]
ExperienceKind = Literal["pitfall", "trick", "script", "template", "case"]
ExperienceStatus = Literal["active", "archived"]
ReportKind = Literal["day", "week", "month"]


# ── reviews ─────────────────────────────────────────────────────────────
class ReviewCreate(BaseModel):
    kind: ReviewKind = "daily"
    period_start: date
    period_end: date
    sections: Optional[Dict[str, str]] = None
    content: Optional[str] = None
    visibility: ReviewVisibility = "private"
    status: ReviewStatus = "draft"
    source: Optional[str] = Field(default=None, max_length=16)
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class ReviewPatch(BaseModel):
    # 声明 kind 只为让服务层回 REVIEW_KIND_IMMUTABLE（见模块 docstring）
    kind: Optional[str] = None
    sections: Optional[Dict[str, str]] = None
    content: Optional[str] = None
    visibility: Optional[ReviewVisibility] = None
    status: Optional[ReviewStatus] = None
    base_version: Optional[int] = None


class ReviewGenerate(BaseModel):
    kind: ReviewKind = "daily"
    period_start: Optional[date] = None  # 缺省 = 本地今天（按 kind 展开周期）


class ReviewOut(BaseModel):
    id: int
    owner_id: Optional[int] = None
    kind: str
    period_start: date
    period_end: date
    sections: Optional[Dict[str, str]] = None
    content: Optional[str] = None
    visibility: str
    status: str
    source: str = "manual"
    # M4b：提交时刻（draft/final 恒为 None；C 批状态机消费）
    submitted_at: Optional[datetime] = None
    body_visible: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


ReviewItem = ApiResponse[ReviewOut]
ReviewListOut = ApiResponse[List[ReviewOut]]


# ── 周报提交与批注（M4b-C，AI助手与数据管理 §5.2 / D-33）───────────
class ReviewStatusPatch(BaseModel):
    """PATCH /reviews/{id}/status：仅允许 submitted → reviewed（幂等）。"""

    status: Literal["reviewed"]


class ReviewCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class ReviewCommentOut(BaseModel):
    id: int
    review_id: int
    owner_id: Optional[int] = None
    author_name: str = ""
    body: str
    created_at: Optional[datetime] = None


ReviewCommentItem = ApiResponse[ReviewCommentOut]
ReviewCommentListOut = ApiResponse[List[ReviewCommentOut]]


# ── documents（知识库）──────────────────────────────────────────────────
class DocumentCreate(TagListCompat, BaseModel):
    title: str = Field(default="", max_length=300)
    body: str = ""
    parent_id: Optional[int] = None
    # TD-36：List[str]（关联表）；legacy 逗号串由 TagListCompat 拆解
    tags: Optional[List[str]] = Field(default=None, description="标签列表；None=不设、[]=清空（PATCH）")


class DocumentPatch(TagListCompat, BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    parent_id: Optional[int] = None
    tags: Optional[List[str]] = None  # None=不动、[]=清空（与任务域同口径）
    base_version: Optional[int] = None


class DocumentOut(BaseModel):
    id: int
    owner_id: Optional[int] = None
    title: str
    body: str
    parent_id: Optional[int] = None
    status: str
    tags: List[str] = Field(default_factory=list)
    share_token: Optional[str] = None
    published_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


class DocumentMeta(BaseModel):
    id: int
    title: str
    parent_id: Optional[int] = None
    status: str
    updated_at: Optional[datetime] = None


class DocumentVersionOut(BaseModel):
    version_no: int
    title: str
    body: str
    created_at: Optional[datetime] = None


class DocumentRollback(BaseModel):
    version_no: int


DocumentItem = ApiResponse[DocumentOut]
DocumentListOut = ApiResponse[List[DocumentOut]]
DocumentMetaListOut = ApiResponse[List[DocumentMeta]]
DocumentVersionListOut = ApiResponse[List[DocumentVersionOut]]


# ── 公开分享（匿名，无信封内部字段；§六）──────────────────────────────
class PublicDocumentOut(BaseModel):
    title: str
    body: str
    published_at: Optional[datetime] = None
    author: Optional[str] = None


# ── experience（经验素材）──────────────────────────────────────────────
class ExperienceCreate(TagListCompat, BaseModel):
    kind: ExperienceKind = "pitfall"
    title: str = Field(default="", max_length=300)
    body: str = ""
    # TD-36：List[str]（关联表）；legacy 逗号串由 TagListCompat 拆解
    tags: Optional[List[str]] = Field(default=None, description="标签列表；None=不设、[]=清空（PATCH）")
    source: Optional[str] = Field(default=None, max_length=16)
    source_ref: Optional[str] = Field(default=None, max_length=64)
    status: ExperienceStatus = "active"
    client_uuid: Optional[str] = Field(default=None, max_length=36)


class ExperiencePatch(TagListCompat, BaseModel):
    # 声明 kind 只为显式回 EXPERIENCE_KIND_IMMUTABLE（见模块 docstring）
    kind: Optional[str] = None
    title: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    tags: Optional[List[str]] = None  # None=不动、[]=清空（与任务域同口径）
    status: Optional[ExperienceStatus] = None
    base_version: Optional[int] = None


class ExperienceOut(BaseModel):
    id: int
    owner_id: Optional[int] = None
    kind: str
    title: str
    body: str
    tags: List[str] = Field(default_factory=list)
    source: str = "manual"
    source_ref: Optional[str] = None
    status: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1


ExperienceItem = ApiResponse[ExperienceOut]
ExperienceListOut = ApiResponse[List[ExperienceOut]]


# ── 报告（M3-C，不落库：事实的即时视图）────────────────────────────────
class ReportGenerate(BaseModel):
    kind: ReportKind = "day"
    anchor: Optional[date] = None  # 缺省 = 本地今天（按 kind 展开周期）


class ReportOut(BaseModel):
    markdown: str
    source: str  # model / mock（与 /ai/* 同约定）
    kind: str
    period_start: date
    period_end: date
    has_review: bool = False  # 同周期是否已有复盘（前端提示「去补复盘」）


ReportItem = ApiResponse[ReportOut]


# ── 运营度量（M3-F：个人计数卡 + 评分卡 + 权重配置）──────────────
class RankingSettingsOut(BaseModel):
    enabled: bool
    weights: Dict[str, int]
    defaults: Dict[str, int]


class RankingSettingsPatch(BaseModel):
    """PUT /settings/ranking：两项都可缺省（只改一项）；权重合法性与合计 100 由服务层拦。"""

    enabled: Optional[bool] = None
    weights: Optional[Dict[str, int]] = None


RankingSettingsItem = ApiResponse[RankingSettingsOut]


class RankingOut(BaseModel):
    """评分卡（enabled=false 时只回开关与权重，不返回分数——§七）。"""

    enabled: bool
    period: str
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    scores: Dict[str, float] = Field(default_factory=dict)
    weights: Dict[str, int] = Field(default_factory=dict)
    total: float = 0.0
    facts: Dict[str, int] = Field(default_factory=dict)
    computed_at: Optional[datetime] = None


RankingItem = ApiResponse[RankingOut]


class DocumentStatTop(BaseModel):
    id: int
    title: str
    views: int = 0
    downloads: int = 0
    shares: int = 0


class DocumentStatsOut(BaseModel):
    """个人计数卡（终身口径）：我的阅览 / 下载 / 分享 + Top 内容。"""

    views: int = 0
    downloads: int = 0
    shares: int = 0
    top: List[DocumentStatTop] = Field(default_factory=list)


DocumentStatsItem = ApiResponse[DocumentStatsOut]