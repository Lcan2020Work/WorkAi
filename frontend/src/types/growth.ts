/**
 * 复盘成长域类型（M3-B，对齐 `app/modules/growth/schemas.py` 的 ReviewOut / ReviewCreate / ReviewPatch）。
 *
 * 三条与服务端直接相关的口径：
 * 1. **四栏是白名单**（`REVIEW_SECTION_KEYS`）：服务端拒绝未知键（REVIEW_SECTIONS_INVALID），
 *    前端保存时永远发全量四键、值统一转字符串，不发 undefined。
 * 2. **kind 创建后不可改**：PATCH 带 kind 会被服务端 422 REVIEW_KIND_IMMUTABLE，
 *    所以 `ReviewPatchPayload` 刻意不声明 kind 字段。
 * 3. **状态单向 draft → final → submitted → reviewed**（D-27 / M4b §5.2）：
 *    定稿后不可回退；定稿要求 `content` 非空（REVIEW_CONTENT_REQUIRED）；
 *    submitted/reviewed 只经专用接口迁移（普通 PATCH 发这两个值会被服务端
 *    REVIEW_STATUS_ROUTE_REQUIRED 拒绝），所以 `ReviewPatchPayload.status`
 *    刻意只声明 draft | final。
 */

export type ReviewKind = 'daily' | 'weekly' | 'monthly'
export type ReviewStatus = 'draft' | 'final' | 'submitted' | 'reviewed'
export type ReviewVisibility = 'private' | 'team'

/** 与服务端 REVIEW_SECTION_KEYS 一一对应（顺序即页面展示顺序）。 */
export const REVIEW_SECTION_KEYS = ['done_right', 'improve', 'tomorrow', 'one_line'] as const
export type ReviewSectionKey = (typeof REVIEW_SECTION_KEYS)[number]
export type ReviewSections = Record<ReviewSectionKey, string>

/** 四栏的展示元数据：label 也用于「按四栏生成成稿」的 Markdown 小节标题。 */
export const REVIEW_SECTION_META: {
  key: ReviewSectionKey
  label: string
  placeholder: string
}[] = [
  { key: 'done_right', label: '做对了', placeholder: '今天做对了什么？哪些判断值得复用……' },
  { key: 'improve', label: '待改进', placeholder: '哪里可以更好？下次怎么避免……' },
  { key: 'tomorrow', label: '明日计划', placeholder: '明天最重要的一件事……' },
  { key: 'one_line', label: '一句话', placeholder: '用一句话总结今天' },
]

export function emptySections(): ReviewSections {
  return { done_right: '', improve: '', tomorrow: '', one_line: '' }
}

export interface Review {
  id: number
  owner_id: number | null
  kind: ReviewKind
  period_start: string
  period_end: string
  sections: Partial<ReviewSections> | null
  content: string | null
  visibility: ReviewVisibility
  status: ReviewStatus
  source: string
  /** M4b：提交时刻（draft/final 恒为 null）；submitted/reviewed 才有值。 */
  submitted_at: string | null
  /** false = 非作者读到的列表行（正文被服务端置空，M-06）。 */
  body_visible: boolean
  created_at: string | null
  updated_at: string | null
  version: number
}

/** 周报批注（M4b-C，report_comments 线性流，按 id 升序）。 */
export interface ReviewComment {
  id: number
  review_id: number
  owner_id: number | null
  author_name: string
  body: string
  created_at: string | null
}

/** POST /reviews 的载荷：只能以草稿创建（服务端拦 final，REVIEW_STATUS_INVALID）。 */
export interface ReviewCreatePayload {
  kind?: ReviewKind
  period_start: string
  period_end: string
  sections?: Partial<ReviewSections>
  content?: string | null
  visibility?: ReviewVisibility
  status?: 'draft'
  source?: string
}

/** PATCH /reviews/{id}：kind 不在白名单（服务端显式 422），这里也不声明。
 *  status 只发 draft|final；submitted/reviewed 走 /submit 与 /status 专用接口。 */
export interface ReviewPatchPayload {
  sections?: Partial<ReviewSections>
  content?: string | null
  visibility?: ReviewVisibility
  status?: 'draft' | 'final'
  base_version?: number
}