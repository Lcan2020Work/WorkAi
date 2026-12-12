/**
 * 知识库类型（M3-D，知识库与度量 §三.2 / §六），与 `modules/growth/schemas.py` 对齐。
 *
 * 三条服务端口径：
 * 1. documents **不进 sync**（D-24）：写一律在线直连，前端离线置灰；
 * 2. 每次保存落一版（title/body 快照），回滚 = 旧内容写回再落一版（历史不可变）；
 * 3. 发布态 `share_token` 即凭据：token_urlsafe(16) 不可枚举，撤销后旧链立即 404。
 */
export type DocumentStatus = 'draft' | 'published' | 'archived'

export interface Document {
  id: number
  owner_id: number | null
  title: string
  body: string
  parent_id: number | null
  status: DocumentStatus
  /** 标签数组（TD-36 起与任务域并轨：Tag 关联表）。 */
  tags: string[]
  share_token: string | null
  published_at: string | null
  created_at: string | null
  updated_at: string | null
  version: number
}

/** 分类树节点元信息（无正文，`GET /kb/tree`）。 */
export interface DocumentMeta {
  id: number
  title: string
  parent_id: number | null
  status: DocumentStatus
  updated_at: string | null
}

export interface DocumentVersion {
  version_no: number
  title: string
  body: string
  created_at: string | null
}

/** 公开面（匿名读，`GET /pub/{token}`；只含展示字段）。 */
export interface PublicDocument {
  title: string
  body: string
  published_at: string | null
  author: string | null
}

export interface DocumentCreatePayload {
  title: string
  body?: string
  parent_id?: number | null
  tags?: string[]
}

export interface DocumentPatchPayload {
  title?: string
  body?: string
  parent_id?: number | null
  /** [] = 清空；缺省 = 不动（与任务域同语义）。 */
  tags?: string[]
  base_version?: number
}