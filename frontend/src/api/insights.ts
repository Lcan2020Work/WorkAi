/**
 * 组长 / BOSS 看板接口客户端（M4b-C，对齐 `app/api/v1/routers/insights.py`）。
 *
 * 信封不复用全局 ApiEnvelope：空态标记在 `meta.note`（'no_group'），
 * 且本接口的 data 直接是成员数组（无分页）。
 */
import client from './client'
import type { InsightMembersPayload } from '@/types/insights'

/** 今日看板：leader 看组内、boss/admin/super_admin 看全员；member 403。 */
export function fetchMembersToday(): Promise<InsightMembersPayload> {
  return client.get<InsightMembersPayload>('/insights/members/today').then((r) => r.data)
}