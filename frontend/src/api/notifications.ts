/**
 * 提醒中心客户端（对齐 `app/api/v1/routers/notifications.py`，M2-D / TD-07）。
 *
 * 提醒来源：自动化规则命中 `notify` 动作时服务端落库（workflow.py）。
 * 不做定时推送（信息管理 §八：M2 只要求「落库 + 可读」），视图层是拉取式：
 * 铃铛挂载时拉一次 + 打开面板时刷新 + 已读后本地递减。
 */
import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type { AppNotification, NotificationList } from '@/types/search'

export interface NotificationQuery {
  /** 1..100，服务端截断。 */
  limit?: number
  unread_only?: boolean
}

export function listNotifications(
  params: NotificationQuery = {},
): Promise<NotificationList | null> {
  return client
    .get<ApiEnvelope<NotificationList>>('/notifications', { params })
    .then((r) => r.data.data)
}

export function markNotificationRead(id: number): Promise<AppNotification | null> {
  return client
    .post<ApiEnvelope<AppNotification>>(`/notifications/${id}/read`)
    .then((r) => r.data.data)
}

/** 全部已读：服务端批量落 read_at，返回值为空信封。 */
export function markAllNotificationsRead(): Promise<void> {
  return client.post('/notifications/read-all').then(() => undefined)
}