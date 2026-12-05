/**
 * 同步接口客户端（对齐 app/api/v1/sync.py）。
 *
 * 这些请求本身是「同步动作」，必须标记 __noQueue —— 否则失败时会被响应拦截器
 * 再排进 outbox，形成「同步请求进同步队列」的自指循环。
 */
import client from './client'
import type {
  ConflictDetail,
  ConflictResolution,
  ConflictSummary,
  PullResult,
  PushOp,
  PushResult,
  SyncStateInfo,
} from '@/types/sync'

interface Envelope<T> {
  data: T
}

export function pushOps(ops: PushOp[], deviceId?: string): Promise<PushResult> {
  return client
    .post<Envelope<PushResult>>(
      '/sync/push',
      { ops, device_id: deviceId },
      {
        __noQueue: true,
        timeout: 60000,
        headers: deviceId ? { 'X-Device-Id': deviceId } : undefined,
      },
    )
    .then((r) => r.data.data)
}

export function fetchSyncState(): Promise<SyncStateInfo> {
  return client
    .get<Envelope<SyncStateInfo>>('/sync/state', { __noQueue: true })
    .then((r) => r.data.data)
}

export function fetchChanges(since: number, limit = 200): Promise<PullResult> {
  return client
    .get<Envelope<PullResult>>('/sync/changes', { params: { since, limit }, __noQueue: true })
    .then((r) => r.data.data)
}

export function fetchConflicts(): Promise<ConflictSummary> {
  return client
    .get<Envelope<ConflictSummary>>('/sync/conflicts', { __noQueue: true })
    .then((r) => r.data.data)
}

/** B6 / TD-15：取单条冲突的两端全量内容，供字段级 diff UI 用。 */
export function fetchConflictDetail(id: number): Promise<ConflictDetail> {
  return client
    .get<Envelope<ConflictDetail>>(`/sync/conflicts/${id}`, { __noQueue: true })
    .then((r) => r.data.data)
}

/**
 * B6 / TD-15：冲突销账（写服务端 sync_conflicts.resolved_at）。
 * 调用红线：必须先 push applied 再 resolve——反过来是假销账（实体未落定）。
 */
export function resolveConflict(
  id: number,
  resolution: ConflictResolution,
): Promise<ConflictDetail> {
  return client
    .post<Envelope<ConflictDetail>>(
      `/sync/conflicts/${id}/resolve`,
      { resolution },
      { __noQueue: true },
    )
    .then((r) => r.data.data)
}
