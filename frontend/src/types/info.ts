/**
 * 信息域三实体类型（captures / materials / events，对齐 `app/modules/info/schemas.py`，M2-B）。
 *
 * 时间口径与 `/tasks` 同一条纪律（types/task.ts 顶注）：时刻字段（`created_at` /
 * `updated_at` / `start_at` / `end_at`）是**库里直出的 naive UTC 串**，必须过
 * `asUtcDate` 解析；`date` / `date_from` / `date_to` 查询参数是**本地日历日**。
 * 与 `/overview` 载荷不同——那边所有时刻带显式 Z（types/overview.ts 顶注），
 * 两套解析函数不能混用。
 *
 * 契约细节见 docs/30-PRODUCT/信息管理.md §三：
 * - capture `kind` 创建后不可改（换类型 = 丢弃重记）；
 * - capture `status` 单向 `pending → filed | discarded`（D-18），回退由服务端 409/422 拦；
 * - material `kind` 创建后不可改（D-22，换类型 = 新建 + 归档旧行）；
 * - material 的 `url` / `rel_path` / `body` 三类字段语义不同，按 kind 必填其中一组。
 */

// ── captures（灵感 / 收件箱）────────────────────────────────────────────
export type CaptureKind = 'text' | 'link'
export type CaptureStatus = 'pending' | 'filed' | 'discarded'

export interface Capture {
  id: number
  owner_id: number | null
  kind: CaptureKind
  content: string
  url: string | null
  status: CaptureStatus
  /** 转出方向：task / material（D-19：跨表动作只走 REST，离线置灰）。 */
  filed_as: 'task' | 'material' | string | null
  /**
   * 转出后的服务端实体 id（**文本化**，信息管理 §三.1）。
   * 离线时 id 恒可用——所以界面可以显示「已转任务 #12」；动作按钮才是置灰对象。
   */
  filed_ref: string | null
  source: string
  created_at: string | null
  updated_at: string | null
  version: number
}

export interface CaptureCreatePayload {
  kind?: CaptureKind
  content: string
  url?: string | null
  source?: string | null
  /** 离线新建的本地引用；服务端按它幂等回映射（M2-A repo 白名单已含 client_uuid）。 */
  client_uuid?: string
}

export interface CapturePatchPayload {
  content?: string
  url?: string | null
  /** 只为让服务端回 CAPTURE_KIND_IMMUTABLE——不含它就永远改不了，也别指望静默 200。 */
  kind?: string
  status?: CaptureStatus
  base_version?: number
}

/** 转任务 / 转资料的可选覆盖：标题缺省取 content 首行（§三.1）。 */
export interface FileCapturePayload {
  title?: string
  project?: string
  priority?: string
  work_date?: string
  tags?: string[]
}

// ── materials（资料库）──────────────────────────────────────────────────
export type MaterialKind = 'link' | 'file' | 'note'
export type MaterialStatus = 'inbox' | 'active' | 'archived'

export interface Material {
  id: number
  owner_id: number | null
  kind: MaterialKind
  title: string
  url: string | null
  file_root_id: number | null
  rel_path: string | null
  body: string | null
  /** 标签数组（TD-36 起与任务域并轨：Tag 关联表；服务端清洗去重，上限 12 个）。 */
  tags: string[]
  source: string
  status: MaterialStatus
  created_at: string | null
  updated_at: string | null
  version: number
}

export interface MaterialCreatePayload {
  kind?: MaterialKind
  title: string
  url?: string | null
  file_root_id?: number | null
  rel_path?: string | null
  body?: string | null
  tags?: string[]
  source?: string | null
  client_uuid?: string
}

export interface MaterialPatchPayload {
  /** 声明只为让服务端回 MATERIAL_KIND_IMMUTABLE（D-22），不会生效。 */
  kind?: string
  title?: string
  url?: string | null
  file_root_id?: number | null
  rel_path?: string | null
  body?: string | null
  /** [] = 清空；缺省 = 不动（与任务域同语义）。 */
  tags?: string[]
  status?: MaterialStatus
  base_version?: number
}

// ── events（日程）───────────────────────────────────────────────────────
export type EventStatus = 'planned' | 'done' | 'canceled'

export interface Event {
  id: number
  owner_id: number | null
  title: string
  /** 必填（服务层缺时回 EVENT_START_REQUIRED）；naive UTC。 */
  start_at: string
  end_at: string | null
  all_day: boolean
  location: string | null
  note: string | null
  /** 与任务的绑定（可空，M2 不做互转的自动派生）。 */
  task_id: number | null
  status: EventStatus
  /** TD-37：所属重复系列（普通事件为 null）；occurrence_date 是本地日历日 YYYY-MM-DD。 */
  recurrence_id: number | null
  occurrence_date: string | null
  created_at: string | null
  updated_at: string | null
  version: number
}

export interface EventCreatePayload {
  title: string
  start_at: string
  end_at?: string | null
  all_day?: boolean
  location?: string | null
  note?: string | null
  task_id?: number | null
  status?: EventStatus
  client_uuid?: string
}

export interface EventPatchPayload {
  title?: string
  start_at?: string
  end_at?: string | null
  all_day?: boolean
  location?: string | null
  note?: string | null
  task_id?: number | null
  status?: EventStatus
  base_version?: number
}

// ── recurrences（TD-37：重复规则真源，物化展开为 events）────────────────
export type RecurrenceFreq = 'daily' | 'weekly' | 'monthly'

/**
 * 系列规则（对齐 `app/modules/info/schemas.py::RecurrenceOut`）。
 * `freq=weekly` 看 `byweekday`（0=周一 … 6=周日，逗号分隔）；`monthly` 看 `month_day`
 * （1-31，短月钳到月末）；`until_date` 为终止日（含，本地日历日；null=无期限）。
 * 本组接口不进同步协议（D-19）：离线时系列操作置灰。
 */
export interface Recurrence {
  id: number
  owner_id: number | null
  title: string
  freq: RecurrenceFreq
  interval: number
  byweekday: string | null
  month_day: number | null
  start_at: string
  end_at: string | null
  all_day: boolean
  location: string | null
  note: string | null
  task_id: number | null
  until_date: string | null
  created_at: string | null
  updated_at: string | null
  version: number
}

export interface RecurrenceCreatePayload {
  title: string
  freq: RecurrenceFreq
  interval?: number
  byweekday?: string | null
  month_day?: number | null
  start_at: string
  end_at?: string | null
  all_day?: boolean
  location?: string | null
  note?: string | null
  task_id?: number | null
  until_date?: string | null
}

export interface RecurrencePatchPayload {
  title?: string
  freq?: RecurrenceFreq
  interval?: number
  byweekday?: string | null
  month_day?: number | null
  start_at?: string
  end_at?: string | null
  all_day?: boolean
  location?: string | null
  note?: string | null
  task_id?: number | null
  until_date?: string | null
  base_version?: number
}

// ── 展示用枚举标签（单一源；视图 / 首屏卡共用，禁止各写一套）────────────
export const CAPTURE_KIND_LABELS: Record<CaptureKind, string> = {
  text: '文本',
  link: '链接',
}

export const CAPTURE_STATUS_LABELS: Record<CaptureStatus, string> = {
  pending: '待处理',
  filed: '已转出',
  discarded: '已丢弃',
}

export const MATERIAL_KIND_LABELS: Record<MaterialKind, string> = {
  link: '链接',
  file: '文件',
  note: '笔记',
}

export const MATERIAL_STATUS_LABELS: Record<MaterialStatus, string> = {
  inbox: '收件箱',
  active: '在用',
  archived: '已归档',
}

export const EVENT_STATUS_LABELS: Record<EventStatus, string> = {
  planned: '计划中',
  done: '已完成',
  canceled: '已取消',
}

export const RECURRENCE_FREQ_LABELS: Record<RecurrenceFreq, string> = {
  daily: '每天',
  weekly: '每周',
  monthly: '每月',
}

/** 星期标签（0=周一，与后端 date.weekday 同口径）；byweekday 选择器复用。 */
export const WEEKDAY_LABELS = ['一', '二', '三', '四', '五', '六', '日'] as const