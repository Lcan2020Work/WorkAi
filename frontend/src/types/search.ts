/**
 * 全局搜索与提醒中心的类型（M2-D，对齐 `app/schemas/search.py` / `notification.py`）。
 *
 * 搜索是**派生数据**（D-20）：`search_index` 不进 change_log、不参与同步，
 * 断网时缓存里没有新的索引行，视图层要如实标注「离线只查本地缓存」而不是假装搜全。
 */

/** 索引四个实体；顺序即视图分组顺序（任务最先——最常被找）。 */
export const SEARCH_ENTITIES = ['task', 'capture', 'material', 'file'] as const
export type SearchEntity = (typeof SEARCH_ENTITIES)[number]

export const SEARCH_ENTITY_LABELS: Record<SearchEntity, string> = {
  task: '任务',
  capture: '灵感',
  material: '资料',
  file: '文件',
}

export interface SearchHit {
  entity: SearchEntity
  id: number
  /** 实体原文标题（服务端从实体表回取，不含分词空格）。 */
  title: string
  snippet: string
}

export interface SearchGroup {
  total: number
  items: SearchHit[]
}

export interface SearchResult {
  q: string
  groups: Record<SearchEntity, SearchGroup>
}

// ── 提醒中心（TD-07）────────────────────────────────────────────────────
export interface AppNotification {
  id: number
  level: string
  title: string
  body: string | null
  source_type: string | null
  source_id: string | null
  /** naive UTC 时间串；null = 未读。 */
  read_at: string | null
  created_at: string | null
}

export interface NotificationList {
  items: AppNotification[]
  unread: number
}