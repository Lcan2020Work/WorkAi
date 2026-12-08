import client from './client'
import type { ApiEnvelope } from '@/types/api'
import { unwrapList, type Paged } from '@/types/api'
import type {
  Document,
  DocumentCreatePayload,
  DocumentMeta,
  DocumentPatchPayload,
  DocumentVersion,
  PublicDocument,
} from '@/types/knowledge'

/**
 * 知识库客户端（M3-D，知识库与度量 §三.2 / §六）。
 *
 * 写操作**在线直连**（D-24：documents 不进 sync，离线由视图置灰明示）；
 * 保存带 `base_version` 乐观锁（409 DOCUMENT_VERSION_CONFLICT）；
 * 公开面 `/pub/{token}` 不挂鉴权（匿名可读，view 由服务端按「IP+文档+日」去重计数）。
 */
export interface DocumentListQuery {
  q?: string
  status?: string
  parent_id?: number
  root?: boolean
  size?: number
  cursor?: string
}

export function listDocuments(query: DocumentListQuery = {}): Promise<Paged<Document>> {
  return client
    .get<ApiEnvelope<Document[]>>('/kb', { params: { size: 50, ...query } })
    .then((r) => unwrapList(r.data))
}

/** 分类树（全量元信息，客户端按 parent_id 组装层级）。 */
export function fetchDocumentTree(): Promise<DocumentMeta[]> {
  return client
    .get<ApiEnvelope<DocumentMeta[]>>('/kb/tree')
    .then((r) => r.data.data ?? [])
}

export function getDocument(id: number): Promise<Document> {
  return client.get<ApiEnvelope<Document>>(`/kb/${id}`).then((r) => r.data.data as Document)
}

export function createDocument(payload: DocumentCreatePayload): Promise<Document> {
  return client.post<ApiEnvelope<Document>>('/kb', payload).then((r) => r.data.data as Document)
}

export function updateDocument(id: number, patch: DocumentPatchPayload): Promise<Document> {
  return client
    .patch<ApiEnvelope<Document>>(`/kb/${id}`, patch)
    .then((r) => r.data.data as Document)
}

export function deleteDocument(id: number): Promise<void> {
  return client.delete(`/kb/${id}`).then(() => undefined)
}

export function listVersions(id: number): Promise<DocumentVersion[]> {
  return client
    .get<ApiEnvelope<DocumentVersion[]>>(`/kb/${id}/versions`)
    .then((r) => r.data.data ?? [])
}

/** 回滚 = 旧版写回主档（再落一版），历史版本不删。 */
export function rollbackDocument(id: number, versionNo: number): Promise<Document> {
  return client
    .post<ApiEnvelope<Document>>(`/kb/${id}/rollback`, { version_no: versionNo })
    .then((r) => r.data.data as Document)
}

export function publishDocument(id: number): Promise<Document> {
  return client.post<ApiEnvelope<Document>>(`/kb/${id}/publish`).then((r) => r.data.data as Document)
}

/** 撤销发布：token 置空，旧链接立即 404。 */
export function unpublishDocument(id: number): Promise<Document> {
  return client
    .post<ApiEnvelope<Document>>(`/kb/${id}/unpublish`)
    .then((r) => r.data.data as Document)
}

/** 公开面读取（匿名）：返回裸对象（PublicDocumentOut，无信封）。 */
export function fetchPublicDocument(token: string): Promise<PublicDocument> {
  return client.get<PublicDocument>(`/pub/${token}`).then((r) => r.data)
}