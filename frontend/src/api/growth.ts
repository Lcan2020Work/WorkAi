/**
 * 复盘成长域接口客户端（对齐 `app/api/v1/routers/reviews.py`，M3-A/B）。
 *
 * 四个会咬人的点：
 * 1. **generate 是命令而非建行**：`POST /reviews/generate` 依赖服务端聚合当天数据，
 *    同周期已有稿时**原样返回既有稿**（幂等不覆盖用户内容）——离线不可排队，
 *    视图层置灰；也不要把它当「新建」重复调用。
 * 2. **create 只能草稿**：服务端拒绝 `status='final'` 创建（REVIEW_STATUS_INVALID），
 *    定稿必须走 PATCH（且要求 content 非空）。
 * 3. **PATCH 的 base_version**：带上用户编辑开始时的 `version` 走乐观锁，
 *    别处已改会 409（多设备场景落 sync_conflicts）；单机刷新重拉即可。
 * 4. **信封**：`{data, meta}`，列表 `meta.total` 在 envelope 外层（unwrapList 拆）。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  Review,
  ReviewComment,
  ReviewCreatePayload,
  ReviewKind,
  ReviewPatchPayload,
} from '@/types/growth'

/** 写请求的幂等键（与 /tasks /captures 同款）：重试不重复建行。 */
function idem(key?: string) {
  return key ? { headers: { 'Idempotency-Key': key } } : undefined
}

export interface ReviewQuery {
  kind?: ReviewKind
  /** period_start 下界（含），本地日历日 YYYY-MM-DD。 */
  date_from?: string
  /** period_start 上界（含）。 */
  date_to?: string
  cursor?: string
  size?: number
}

export function listReviews(params: ReviewQuery = {}): Promise<Paged<Review>> {
  return client
    .get<ApiEnvelope<Review[]>>('/reviews', { params })
    .then((r) => unwrapList(r.data))
}

export function getReview(id: number): Promise<Review | null> {
  return client.get<ApiEnvelope<Review>>(`/reviews/${id}`).then((r) => r.data.data)
}

/**
 * 生成周期草稿（服务端聚合当天任务 / 专注时长，§四）。
 * 幂等：同周期已有稿原样返回（D-23），不会覆盖用户已写内容——但会拉回服务端版本，
 * 调用方若本地有未保存编辑应先落盘（页面已做本地暂存保护）。
 */
export function generateReviewDraft(
  kind: ReviewKind,
  periodStart?: string,
  idemKey?: string,
): Promise<Review | null> {
  return client
    .post<ApiEnvelope<Review>>(
      '/reviews/generate',
      { kind, period_start: periodStart ?? null },
      idem(idemKey),
    )
    .then((r) => r.data.data)
}

export function createReview(
  payload: ReviewCreatePayload,
  idemKey?: string,
): Promise<Review | null> {
  return client
    .post<ApiEnvelope<Review>>('/reviews', payload, idem(idemKey))
    .then((r) => r.data.data)
}

export function updateReview(
  id: number,
  patch: ReviewPatchPayload,
  idemKey?: string,
): Promise<Review | null> {
  return client
    .patch<ApiEnvelope<Review>>(`/reviews/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

export function deleteReview(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/reviews/${id}`, idem(idemKey)).then((r) => r.data)
}

// ── 周报提交 / 已阅 / 批注（M4b-C，AI助手与数据管理 §5.2）────────────────

/** 提交给组长：final → submitted，服务端强制 visibility='team' 并通知组长（幂等）。 */
export function submitReview(id: number): Promise<Review | null> {
  return client.post<ApiEnvelope<Review>>(`/reviews/${id}/submit`).then((r) => r.data.data)
}

/** 标记已阅：仅 submitted → reviewed（幂等，report:review(group) 即组长）。 */
export function markReviewReviewed(id: number): Promise<Review | null> {
  return client
    .patch<ApiEnvelope<Review>>(`/reviews/${id}/status`, { status: 'reviewed' })
    .then((r) => r.data.data)
}

/** 批注流（线性，按 id 升序；作者/组内监督者/全局只读可见）。 */
export function listReviewComments(id: number): Promise<ReviewComment[]> {
  return client
    .get<ApiEnvelope<ReviewComment[]>>(`/reviews/${id}/comments`)
    .then((r) => r.data.data ?? [])
}

/** 新增批注（report:review(group)）；首条批注服务端自动把状态置 reviewed。 */
export function addReviewComment(id: number, body: string): Promise<ReviewComment | null> {
  return client
    .post<ApiEnvelope<ReviewComment>>(`/reviews/${id}/comments`, { body })
    .then((r) => r.data.data)
}