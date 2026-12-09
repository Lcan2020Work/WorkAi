/**
 * 组长 / BOSS 看板类型（M4b-C，对齐 `app/schemas/insights.py` 的 InsightMemberOut）。
 *
 * 数字口径全部复用 /overview 谓词：done_today = done_between、open_overdue =
 * open_until 欠账口径、focus_min_today = focus_on（§5.1，不另立聚合 SQL）。
 */

export interface InsightMember {
  user_id: number
  username: string
  display_name: string
  role: string
  done_today: number
  open_overdue: number
  focus_min_today: number
  /** 本人 tasks 的 MAX(updated_at)，UTC ISO；无任务为 null。 */
  last_activity_at: string | null
  /** 今日 daily 复盘已成稿（final/submitted/reviewed）。 */
  review_submitted_today: boolean
}

/** GET /insights/members/today 原样信封：空态在 meta.note='no_group'（§5.1）。 */
export interface InsightMembersPayload {
  data: InsightMember[] | null
  meta: { note?: string | null } | null
}