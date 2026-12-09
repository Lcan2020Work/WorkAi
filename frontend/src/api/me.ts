/**
 * 个人中心与设置补齐客户端（M4b-E，对齐 `app/api/v1/routers/me.py` / `settings.py`）。
 *
 * 约定：
 * - `/me/*` 登录即可（无权限点）；`/settings/ai|notify` 需 `settings:read` /
 *   `settings:*`（仅管理员；单机 AUTH 关闭时本地虚拟用户是 super_admin）。
 * - 档案 / 偏好 / 时段的写接口都幂等且体积小：断网时由 client 拦截器进离线队列，
 *   联网后整批补传（ADR-004）；调用方无需额外处理。
 */
import client from './client'

import type { ApiEnvelope } from '@/types/api'
import type {
  AiProvider,
  NotifySchedule,
  Preferences,
  Profile,
  ProfilePatch,
  UsageCounts,
} from '@/types/me'

export function getProfile(): Promise<Profile> {
  return client.get<ApiEnvelope<Profile>>('/me/profile').then((r) => r.data.data as Profile)
}

export function updateProfile(patch: ProfilePatch): Promise<Profile> {
  return client
    .patch<ApiEnvelope<Profile>>('/me/profile', patch)
    .then((r) => r.data.data as Profile)
}

export function getPreferences(): Promise<Preferences> {
  return client
    .get<ApiEnvelope<Preferences>>('/me/preferences')
    .then((r) => r.data.data as Preferences)
}

export function updatePreferences(prefs: Preferences): Promise<Preferences> {
  return client
    .put<ApiEnvelope<Preferences>>('/me/preferences', prefs)
    .then((r) => r.data.data as Preferences)
}

export function getUsageCounts(): Promise<UsageCounts> {
  return client.get<ApiEnvelope<UsageCounts>>('/me/usage').then((r) => r.data.data as UsageCounts)
}

/** GET /settings/ai：provider 只读掩码（网页不写 key，D-18）。 */
export function getAiProvider(): Promise<AiProvider> {
  return client
    .get<ApiEnvelope<AiProvider>>('/settings/ai')
    .then((r) => r.data.data as AiProvider)
}

export function getNotifySchedule(): Promise<NotifySchedule> {
  return client
    .get<ApiEnvelope<NotifySchedule>>('/settings/notify')
    .then((r) => r.data.data as NotifySchedule)
}

export function updateNotifySchedule(schedule: NotifySchedule): Promise<NotifySchedule> {
  return client
    .put<ApiEnvelope<NotifySchedule>>('/settings/notify', schedule)
    .then((r) => r.data.data as NotifySchedule)
}