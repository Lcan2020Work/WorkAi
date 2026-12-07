/**
 * 首屏聚合类型（与 `backend/app/schemas/overview.py` 对齐，§三 / §四）。
 *
 * 卡片信封用**可辨识联合**而不是 `{ available; data?: T }`：后者允许
 * `{available:false, data:{}}` 这种「没接上却给了空数据」的形态存在，而 §三 规则 1
 * 明令禁止（分不清「没有」和「没接」）。类型层禁掉之后，渲染代码不判 `available`
 * 就取不到 `data`，编译期挡得住「顺手写个 `card.data.count || 0`」。
 *
 * 两套时间口径同时出现在**同一份载荷**里，这是本接口最容易出错的地方：
 * - 日期字段（`meta.date` / `day` / `week_start` / `due_date`）= **本地日历日**；
 * - 时刻字段（`generated_at` / `done_at` / `completed_at`）= **带 Z 的 UTC 串**。
 * 两者在 UTC+8 下相差 8 小时却长得很像。`/tasks` 那边是 naive UTC（见 types/task.ts
 * 顶注），所以**这两套不能用同一个解析函数**。
 */
import type { OutcomeKind, TaskStatus } from './task'

/** 单卡降级错误体（§三 规则 2）：`details.card` 就是卡片键，用来定位“是哪一格坏了”。 */
export interface CardError {
  code: string
  details?: { card?: string }
}

/**
 * `available:false` 的两种成因必须分开说，否则会互相伪装：
 * - `reason`：里程碑未到，**设计上就该如此**（D-4；M2-A 起仅当某卡被临时关掉时才出现）→ 文案「{reason} 起提供」；
 * - `error`：这张卡本轮构建抛了错 → 文案「暂时取不到」，且**只灰这一格**。
 */
export type Unavailable =
  | { available: false; reason: string; error?: undefined }
  | { available: false; reason?: undefined; error: CardError }

export type CardState<T> = { available: true; data: T } | Unavailable

/**
 * 取卡数据的唯一合法姿势：不可用一律给 `null`，**不拿 0 兜底**（§三 规则 2）。
 * 拿到 null 就渲染占位；写成 `cardData(x)?.count ?? 0` 等于把「没接上」伪装成「没有」。
 */
export function cardData<T>(card: CardState<T> | undefined): T | null {
  return card && card.available ? card.data : null
}

export interface TodoItem {
  id: number
  title: string
  status: string
  priority: string
  due_date: string | null
  project: string | null
  spent_min: number
  is_key: boolean
  /**
   * `work_date < today` 且未完成。**文案不得写「已逾期」**——§九 D-5 已拍板：
   * 该口径按计划归属日算，与 `due_date` 无关（实测 due_date 覆盖率仅 3/8），
   * 红标与「截止日还在未来」并排会被当成数据错误。显示作「欠账」/「往日未完成」。
   */
  overdue: boolean
  version: number
}

export interface TodoCard {
  /** 去掉 LIMIT 的全量数；`items.length` 可能小于它（top_n 只截列表）。 */
  count: number
  overdue_count: number
  items: TodoItem[]
}

export interface DoneItem {
  id: number
  title: string
  project: string | null
  /** `COALESCE(completed_at, updated_at)`，带 Z 的 UTC。 */
  done_at: string | null
  spent_min: number
}

export interface DoneCard {
  count: number
  items: DoneItem[]
  /** 今日专注分钟：按 `work_date` 归集，与 count（按 completed_at）**口径独立**。
   *  「完成 1 条但投入 0 分钟」是**正确组合**，前端不得由一个推另一个（§四.3）。 */
  focus_min: number
}

export interface ProjectItem {
  id: number
  name: string
  status: string
  color: string | null
  total: number
  done: number
  doing: number
  blocked: number
  spent_min: number
  /** null = 无分母（显示「—」）；0 = 有分母但一条没做完。两者语义不同，不可互换。 */
  progress: number | null
  overdue_count: number | null
  /** M1 恒 false：Local Bridge 属 M2。字段存在 ≠ 功能可用，占位页不得伪装。 */
  openable: boolean
}

export interface ProjectsCard {
  count: number
  items: ProjectItem[]
}

export interface TrendPoint {
  date: string
  total: number
  done: number
}

export interface WeekRateCard {
  rate: number | null
  done: number
  total: number
  week_start: string
  week_end: string
  /** 上一自然周**同口径**，是「同比上周」的唯一来源（§五.3：不得前端另算）。 */
  prev_rate: number | null
  trend: TrendPoint[]
}

export interface OutcomeItem {
  id: number
  title: string
  kind: OutcomeKind | string
  completed_at: string | null
}

export interface OutcomesCard {
  counts: Partial<Record<OutcomeKind, number>>
  items: Partial<Record<OutcomeKind, OutcomeItem[]>>
  /** 今天一条都没打标 → false，前端显示引导文案而不是五个 0（§四.6）。 */
  flagged: boolean
}

export interface QuoteCard {
  text: string
  day: string
  source: string
  index: number
  /** 「手动换一条」靠 `(index + 1) % count` 本地轮换且不写库，所以 count 是必需字段。 */
  count: number
}

/** 状态分布五态（对齐后端 `WORK_STATUSES`，排除 archived；§四.8 / D-7）。 */
export type WorkStatus = Exclude<TaskStatus, 'archived'>

export interface StatusBucket {
  /** 恒五键（服务端缺省补 0）；archived 不进分布。 */
  by_status: Record<WorkStatus, number>
  /** 五键之和，服务端算，前端不做加法。 */
  total: number
  /** 不带状态过滤（含 note/archived），与 DoneCard.focus_min 同口径——同屏两个「今日专注」必须相等。 */
  focus_min: number
}

export interface StatusCountsCard {
  /** `work_date == today`：与 todo_open 的 `<=today` 刻意不同（历史欠账归待办卡）。 */
  today: StatusBucket
  /** 自然周 [week_start, today]，含 note；与 week_rate 分母用途不同，禁止互相对账。 */
  week: StatusBucket
}

/** 九张卡：六张 M1 落地；后三张自 M2-A 接真（`available:true` + `data`，信息管理 §四）。 */
export interface InboxItem {
  id: number
  kind: string
  /** content 首行截断，与 /inbox 明细列表同口径（§四.9）。 */
  content_short: string
  /** 带 Z 的 UTC（本载荷全局约定），与 /captures 的 naive UTC 不同——不能混用解析函数。 */
  created_at: string | null
}

export interface InboxCard {
  /** 谓词 `status='pending'`，与 `GET /captures?status=pending` 的 `meta.total` 同口径。 */
  count: number
  items: InboxItem[]
}

export interface ScheduleItem {
  id: number
  title: string
  /** 带 Z 的 UTC；跨天事件在相邻两天都出现（信息管理 §三.3）。 */
  start_at: string | null
  end_at: string | null
  all_day: boolean
}

export interface ScheduleCard {
  /** 谓词同 `GET /events?date=<today>`，与明细页条数锚点对齐。 */
  count: number
  items: ScheduleItem[]
}

/** 快速收集入口卡：**不返回列表**，只回入口元信息（信息管理 §四）。 */
export interface CaptureCard {
  hotkey: string
  /** 服务端基准值恒 true（全局快捷键属桌面形态）；M2-C 起前端按本机桥状态覆盖渲染。 */
  desktop_only: boolean
}

export interface OverviewCards {
  todo_open: CardState<TodoCard>
  done_today: CardState<DoneCard>
  projects: CardState<ProjectsCard>
  week_rate: CardState<WeekRateCard>
  outcomes: CardState<OutcomesCard>
  quote: CardState<QuoteCard>
  inbox: CardState<InboxCard>
  schedule: CardState<ScheduleCard>
  capture: CardState<CaptureCard>
}

export type OverviewCardKey = keyof OverviewCards

export interface OverviewMeta {
  /** 本地日历日：所有「今日/本周」口径的唯一基准，前端不得用 `new Date()` 另取。 */
  date: string
  week_start: string
  tz: string
  generated_at: string
  /** `MAX(change_log.id)`：用来诊断「屏幕上的数字是几点几分的世界」。 */
  snapshot_cursor: number
}

export interface OverviewPayload {
  meta: OverviewMeta
  cards: OverviewCards
  /** 顶层字段而不是第十张卡（§四.8 / D-7）：信封三规则同样适用，取数走 cardData。 */
  status_counts: CardState<StatusCountsCard>
}
