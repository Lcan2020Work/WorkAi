"""首屏聚合 schema（[工作中心.md §三/§四](../../../docs/30-PRODUCT/工作中心.md)）。

三条可测的卡片规则（不是排版说明）：
1. `available:false` 的卡**不得出现 `data` 字段**——出现了就分不清「没有」和「没接」；
2. 单卡数据源异常 → 该卡局部降级、HTTP 仍 200，其余卡正常返回；
   **异常绝不允许降级成数字 `0`**（`0` 是一个结论，会被用户当成事实）；
3. `available:true` 的卡内计数型字段必须是非负整数，比率型字段无分母时为 `null`
   （前端显示「—」）。`0` 与 `null` 语义不同，不能互换。

时区约定（与 /tasks 刻意不同，理由在此）：本载荷里**所有时刻型字段都是带显式 `Z` 的
UTC 字符串**，而所有日期型字段都是**本地日历日**。/tasks 沿用历史约定（naive UTC 串，
前端靠 `date.ts` 的 `asUtcDate` 补上时区）；但首屏卡片同时携带「本地今天」与
「UTC 完成时刻」，两者相差 8 小时却长得几乎一样，靠调用方记住约定迟早翻车——
TD-29 修的就是「naive UTC 串被当本地解析 → 显示慢 8 小时」。本接口是新建的，
没有历史包袱，所以把基准写在值里而不是写在注释里。
"""

from datetime import date
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

OVERVIEW_CARDS = (
    "todo_open",
    "done_today",
    "projects",
    "week_rate",
    "outcomes",
    "quote",
    "inbox",
    "schedule",
    "capture",
)
# 信息管理三卡（M2-A 起接真，available 恒 true）。常量保留给测试与文档对账用：
# 它们是九卡里的「信息域缺口」，M1 曾以 pending("M2") 占位，现在是真实数据卡。
M2_CARDS = ("inbox", "schedule", "capture")


# ── §四.2 今日待办（含逾期）──────────────────────────────────────────────
class TodoItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    status: str
    priority: str
    due_date: Optional[date] = None
    project: Optional[str] = None
    spent_min: int = 0
    is_key: bool = False
    overdue: bool = False  # work_date < today → 前端红标
    version: int = 1


class TodoCard(BaseModel):
    count: int  # 去掉 LIMIT 的总数（含逾期）
    overdue_count: int
    items: List[TodoItem] = Field(default_factory=list)


# ── §四.3 已完成任务（今日）──────────────────────────────────────────────
class DoneItem(BaseModel):
    id: int
    title: str
    project: Optional[str] = None
    done_at: Optional[str] = None  # COALESCE(completed_at, updated_at)，带 Z 的 UTC
    spent_min: int = 0


class DoneCard(BaseModel):
    count: int
    items: List[DoneItem] = Field(default_factory=list)
    focus_min: int


# ── §四.4 进行中项目──────────────────────────────────────────────────────
class ProjectItem(BaseModel):
    id: int
    name: str
    status: str
    color: Optional[str] = None
    total: int = 0
    done: int = 0
    doing: int = 0
    blocked: int = 0
    spent_min: int = 0
    # 无分母 → null（显示「—」）而不是 0.0：把「一条还没做」显示成「进度 0%」
    # 等于伪造了一个结论
    progress: Optional[float] = None
    overdue_count: Optional[int] = None
    # M1 恒 false：root_path / open_command 字段已就位，但 Local Bridge 属 M2（需求 2）。
    # 字段存在 ≠ 功能可用，占位页不得伪装。
    openable: bool = False


class ProjectsCard(BaseModel):
    count: int
    items: List[ProjectItem] = Field(default_factory=list)


# ── §四.5 本周任务完成率──────────────────────────────────────────────────
class TrendPoint(BaseModel):
    date: date
    total: int
    done: int


class WeekRateCard(BaseModel):
    rate: Optional[float] = None  # 分母 0 → null，不是 0.0
    done: int
    total: int
    week_start: date
    week_end: date
    prev_rate: Optional[float] = None  # 上一自然周同口径，「同比上周」的唯一来源
    trend: List[TrendPoint] = Field(default_factory=list)


# ── §四.6 今日工作成果（骨架）────────────────────────────────────────────
class OutcomeItem(BaseModel):
    id: int
    title: str
    kind: str
    completed_at: Optional[str] = None  # 带 Z 的 UTC，与 DoneItem.done_at 同约定


class OutcomesCard(BaseModel):
    counts: Dict[str, int] = Field(default_factory=dict)
    items: Dict[str, List[OutcomeItem]] = Field(default_factory=dict)
    # 今天一条都没打标 → false，前端据此显示引导文案「标记一条今天的工作成果」，
    # 而不是光秃秃五个 0 让用户以为功能坏了。
    flagged: bool = False


# ── §四.7 勉励的话语──────────────────────────────────────────────────────
class QuoteCard(BaseModel):
    text: str
    day: date
    source: str = "static"  # 恒 static；接 AI 生成属 P2 且要先解决「配了 key 就外发内容」
    index: int
    # 文档 §四.7 的样例只给了 {text, day, source, index}，但前端「手动换一条」是本地
    # `(index+1) % len` 轮换且不写库——没有 len 就无法轮换。count 是这条契约的必要
    # 组成，已回写修订到 工作中心.md §四.7。
    count: int
    # TD-31 收口（M2-D）：只给 count 算得出序号、取不到下一条文本；把全量数组一起
    # 下发（63 条约几 KB），前端本地轮换离线也可用，不新增按需接口。
    items: List[str] = Field(default_factory=list)


# ── §四.9 收件箱 / §四.10 今日日程 / §四.11 快速收集（信息管理三卡）────
class InboxItem(BaseModel):
    id: int
    kind: str
    content_short: str  # content 首行截断，与明细页列表同口径（§四.9）
    created_at: Optional[str] = None  # 带 Z 的 UTC，与本载荷全局约定一致


class InboxCard(BaseModel):
    # 谓词 status='pending'，与 `GET /captures?status=pending` 的 meta.total 同口径
    count: int
    items: List[InboxItem] = Field(default_factory=list)


class ScheduleItem(BaseModel):
    id: int
    title: str
    start_at: Optional[str] = None  # 带 Z 的 UTC
    end_at: Optional[str] = None
    all_day: bool = False


class ScheduleCard(BaseModel):
    # 谓词同 `GET /events?date=<today>`：跨天事件在相邻两天都出现（§三.3）
    count: int
    items: List[ScheduleItem] = Field(default_factory=list)


class CaptureCard(BaseModel):
    """快速收集入口卡：**不返回列表**，只回入口元信息（§四.11）。

    `desktop_only` 是基准值（全局快捷键本就是桌面形态专属）；M2-C 接入
    Local Bridge 后，前端按本机桥状态覆盖渲染标注（D-17）——服务端不探测
    客户端形态，也不自称知道得更多。
    """

    hotkey: str = "Ctrl+Shift+Space"
    desktop_only: bool = True


# ── §四.8 状态分布（顶层字段，不是第十张卡，D-7）──────────────────────
class StatusBucket(BaseModel):
    # 恒五键 WORK_STATUSES（排除 archived），缺省键补 0；前端按固定键取值
    by_status: Dict[str, int]
    total: int  # 五键之和，服务端算，前端不做加法
    # SUM(spent_min) 不带状态过滤（含 note/archived），与 DoneCard.focus_min 同口径
    focus_min: int


class StatusCountsCard(BaseModel):
    # work_date == today：与 todo_open 的 <=today 刻意不同（历史欠账归待办卡）
    today: StatusBucket
    # work_date ∈ [week_start, today]，含 note；与 week_rate 分母用途不同，禁止对账
    week: StatusBucket


# ── 顶层──────────────────────────────────────────────────────────────────
class OverviewMeta(BaseModel):
    date: date  # 本地日历日，所有 today 口径的唯一基准
    week_start: date
    tz: str
    generated_at: str  # 带 Z 的 UTC，与 change_log.ts 同基准
    snapshot_cursor: int  # MAX(change_log.id)：诊断「这些数字是几点几分的世界」


class OverviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: OverviewMeta
    cards: Dict[str, Any]
    # 顶层字段而不是第十张卡（§四.8 / D-7）：cards 键集恒为 OVERVIEW_CARDS 九元组，
    # 冒烟 len(cards)==9 断言不变；信封三规则同样适用（可用/降级同 _build_safely）。
    status_counts: Dict[str, Any]


# ── 信封装配（§三 三条规则的落点）────────────────────────────────────────
def available(data: BaseModel) -> dict:
    """可用卡 → `{"available": true, "data": {...}}`。

    这里用 `mode="json"` 而不是 `exclude_none=True`：卡片里的 `rate` / `progress`
    在无分母时**必须是 null**（规则 3），而全局排除 None 会把「没有分母」变成
    「字段缺失」，前端就无从区分该显示「—」还是「0%」。两者都需要，所以
    None 保留、日期交给 pydantic 转字符串。
    """
    return {"available": True, "data": data.model_dump(mode="json")}


def pending(reason: str) -> dict:
    """里程碑未到的卡：只有 available + reason，**不带 data 键**（规则 1）。"""
    return {"available": False, "reason": reason}


def degraded(card: str) -> dict:
    """单卡数据源异常 → 局部降级（规则 2），HTTP 仍 200。"""
    return {
        "available": False,
        "error": {"code": "OVERVIEW_CARD_UNAVAILABLE", "details": {"card": card}},
    }
