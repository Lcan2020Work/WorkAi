/**
 * 全局搜索客户端（对齐 `app/api/v1/routers/search.py`，M2-D）。
 *
 * 与直接 `client.get` 的两点差别：
 * 1. `q` 空串会被服务端 422（SEARCH_QUERY_REQUIRED）——调用方（搜索页/命令面板）
 *    先 trim 再发，不把「空查询」当一次失败去弹错。
 * 2. 离线时搜索**不出队**：FTS 索引在服务端，本地没有副本；视图层按
 *    `offline.online` 置灰并如实标注，而不是排队一个注定过期的查询。
 */
import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type { SearchEntity, SearchResult } from '@/types/search'

export interface SearchQuery {
  q: string
  /** 逗号分隔的实体白名单；缺省 = 四组全查。 */
  types?: string
}

export function search(q: string, types?: SearchEntity[]): Promise<SearchResult | null> {
  const params: SearchQuery = { q }
  if (types?.length) params.types = types.join(',')
  return client.get<ApiEnvelope<SearchResult>>('/search', { params }).then((r) => r.data.data)
}

/** reindex 兜底：全量重建 FTS 索引（legacy 双写桥的漂移靠它收敛）。 */
export function reindex(): Promise<Record<string, number> | null> {
  return client
    .post<ApiEnvelope<{ counts: Record<string, number> }>>('/search/reindex')
    .then((r) => r.data.data?.counts ?? null)
}