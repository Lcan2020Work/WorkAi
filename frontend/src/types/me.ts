/**
 * 个人中心类型（M4b-E，对齐 `app/schemas/me.py`）。
 *
 * 字段保持后端 snake_case 原样：档案 / 偏好 / 设置补齐与 `types/auth.ts` 同纪律，
 * 不做驼峰转换（字段名错一位 = 静默 undefined）。
 */

/** 默认首屏白名单（与后端 `user_prefs.ALLOWED_PAGES` 同源；不含 /insights）。 */
export type DefaultPage = '/overview' | '/tasks/today' | '/schedule'

/** GET/PATCH /me/profile 的档案可读面（username / role / primary_group 只读）。 */
export interface Profile {
  id: number
  username: string
  display_name: string
  email: string | null
  phone: string | null
  job_title: string | null
  avatar: string | null
  role: string
  primary_group_id: number | null
  primary_group_name: string
  last_login_at: string | null
}

/** PATCH 白名单（username / role 等出现即 422，见 ProfilePatch extra=forbid）。 */
export interface ProfilePatch {
  display_name?: string | null
  email?: string | null
  phone?: string | null
  job_title?: string | null
  avatar?: string | null
}

/** users.ext 三键偏好（PUT 全量；service 层还会再收敛一次）。 */
export interface Preferences {
  default_page: DefaultPage
  card_order: string[]
  reminder_time: string
}

/** 成就与用量：本人 8 表行数切片（§七「不新造聚合」）。 */
export interface UsageCounts {
  tasks: number
  time_entries: number
  captures: number
  materials: number
  events: number
  reviews: number
  documents: number
  experiences: number
}

/** GET /settings/ai：只读掩码（真值在 .env；网页不写 key）。 */
export interface AiProvider {
  configured: boolean
  base_url: string
  model: string
  key_masked: string
}

/** GET/PUT /settings/notify：作业到点时刻（本地时区 HH:MM）。 */
export interface NotifySchedule {
  overdue_at: string
  review_reminder_at: string
}