/**
 * 经验素材接口客户端（对齐 `app/api/v1/routers/experience.py`，M3-E）。
 *
 * 三处与普通 CRUD 不同：
 * 1. **列表检索双通道**：`GET /experience?q=` 是 LIKE（标题/正文/标签），适合
 *    边筛边看；「FTS 全文检索」走 `GET /search?types=experience`（FTS5，带片段），
 *    本页搜索框在线时用后者，理由是 rank + snippet 比 LIKE 更懂中文词。
 * 2. **写请求可离线排队**：/experience 与 /experience/{id} 已在 offline 协议化，
 *    断网时由拦截器入队（与 reviews 同款），调用方按 isQueuedError 分支提示。
 * 3. **乐观锁**：PATCH 带 base_version，别处已改会 409
 *    EXPERIENCE_VERSION_CONFLICT（单机刷新重拉即可）。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  Experience,
  ExperienceCreatePayload,
  ExperienceKind,
  ExperiencePatchPayload,
  ExperienceStatus,
} from '@/types/experience'

/** 写请求的幂等键（与 /reviews /materials 同款）：重试不重复建行。 */
function idem(key?: string) {
  return key ? { headers: { 'Idempotency-Key': key } } : undefined
}

export interface ExperienceQuery {
  kind?: ExperienceKind
  status?: ExperienceStatus
  /** LIKE 检索（标题/正文/标签）；FTS 见 searchExperienceFts。 */
  q?: string
  cursor?: string
  size?: number
}

export function listExperience(params: ExperienceQuery = {}): Promise<Paged<Experience>> {
  return client
    .get<ApiEnvelope<Experience[]>>('/experience', { params })
    .then((r) => unwrapList(r.data))
}

export function getExperience(id: number): Promise<Experience | null> {
  return client.get<ApiEnvelope<Experience>>(`/experience/${id}`).then((r) => r.data.data)
}

export function createExperience(
  payload: ExperienceCreatePayload,
  idemKey?: string,
): Promise<Experience | null> {
  return client
    .post<ApiEnvelope<Experience>>('/experience', payload, idem(idemKey))
    .then((r) => r.data.data)
}

export function updateExperience(
  id: number,
  patch: ExperiencePatchPayload,
  idemKey?: string,
): Promise<Experience | null> {
  return client
    .patch<ApiEnvelope<Experience>>(`/experience/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

export function deleteExperience(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/experience/${id}`, idem(idemKey)).then((r) => r.data)
}

// ── FTS 检索（/search?types=experience）────────────────────────────────
/** 搜索命中（`app/schemas/search.py` 的 SearchHit 子集，实体固定 experience）。 */
export interface ExperienceHit {
  id: number
  title: string
  snippet: string
}

interface SearchGroupsOut {
  q: string
  groups: Record<string, { total: number; items: ExperienceHit[] }>
}

/**
 * 经验素材 FTS5 检索：索引在服务端（D-20 派生数据），离线不可用——
 * 视图层按 `offline.online` 置灰，不排队注定过期的查询。
 */
export function searchExperienceFts(q: string): Promise<ExperienceHit[]> {
  return client
    .get<ApiEnvelope<SearchGroupsOut>>('/search', { params: { q, types: 'experience' } })
    .then((r) => r.data.data?.groups?.experience?.items ?? [])
}