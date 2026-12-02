/**
 * 同步接口客户端（对齐 app/api/v1/sync.py）。
 *
 * 这些请求本身是「同步动作」，必须标记 __noQueue —— 否则失败时会被响应拦截器
 * 再排进 outbox，形成「同步请求进同步队列」的自指循环。
 */
import client from './client'
import type { ConflictSummary, PullResult, PushOp, PushResult, SyncStateInfo } from '@/types/sync'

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
