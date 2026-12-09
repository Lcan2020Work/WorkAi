/**
 * 数据管理接口客户端（M4b-D，对齐 `app/api/v1/routers/admin_data.py`）。
 *
 * 离线纪律：本模块全部写动作 `__noQueue: true`——备份/恢复/重置/组管理都是
 * 「必须连上后端才有意义」的管理操作，绝不能进离线队列在联网后自动重放
 * （重放一次 db:reset 就是灾难，恢复更不能被排队补传）。
 * 只读查询（列表/审计/存储）走普通 GET，离线时请求失败由调用方提示。
 */
import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type {
  AdminGroup,
  AdminUserLite,
  AuditPage,
  AuditQuery,
  BackupItem,
  BackupListData,
  DbResetResult,
  GroupCreateBody,
  GroupPatchBody,
  ImportResult,
  RegistrationState,
  RestoreResult,
  SecretRotateResult,
  StorageStats,
} from '@/types/dataAdmin'

const NO_QUEUE = { __noQueue: true }

// ── 备份 / 恢复 ─────────────────────────────────────────────────────────
export function listBackups(): Promise<ApiEnvelope<BackupListData>> {
  return client.get<ApiEnvelope<BackupListData>>('/admin/backups').then((r) => r.data)
}

export function createBackup(): Promise<ApiEnvelope<BackupItem>> {
  return client.post<ApiEnvelope<BackupItem>>('/admin/backups', null, NO_QUEUE).then((r) => r.data)
}

export function restoreBackup(name: string): Promise<ApiEnvelope<RestoreResult>> {
  return client
    .post<ApiEnvelope<RestoreResult>>(
      `/admin/backups/${encodeURIComponent(name)}/restore`,
      null,
      NO_QUEUE,
    )
    .then((r) => r.data)
}

// ── 存储 / 导出 / 导入 ──────────────────────────────────────────────────
export function fetchStorage(): Promise<ApiEnvelope<StorageStats>> {
  return client.get<ApiEnvelope<StorageStats>>('/admin/storage').then((r) => r.data)
}

/** 导出为文件流（JSON 全量 / CSV 单表）。 */
export function exportFile(format: 'json' | 'csv', table?: string): Promise<Blob> {
  return client
    .get('/admin/export', {
      params: { format, table },
      responseType: 'blob',
      __noQueue: true,
    })
    .then((r) => r.data as Blob)
}

export function importJson(
  payload: unknown,
  mode: 'merge' | 'overwrite',
): Promise<ApiEnvelope<ImportResult>> {
  return client
    .post<ApiEnvelope<ImportResult>>('/admin/import', payload, { params: { mode }, ...NO_QUEUE })
    .then((r) => r.data)
}

// ── 危险区（仅 super_admin）─────────────────────────────────────────────
export function dbReset(confirm: string): Promise<ApiEnvelope<DbResetResult>> {
  return client
    .post<ApiEnvelope<DbResetResult>>('/admin/db/reset', { confirm }, NO_QUEUE)
    .then((r) => r.data)
}

export function rotateSecret(): Promise<ApiEnvelope<SecretRotateResult>> {
  return client
    .post<ApiEnvelope<SecretRotateResult>>('/admin/secret/rotate', null, NO_QUEUE)
    .then((r) => r.data)
}

export function getRegistration(): Promise<ApiEnvelope<RegistrationState>> {
  return client.get<ApiEnvelope<RegistrationState>>('/admin/registration').then((r) => r.data)
}

export function toggleRegistration(enabled: boolean): Promise<ApiEnvelope<RegistrationState>> {
  return client
    .post<ApiEnvelope<RegistrationState>>(
      '/admin/registration/toggle',
      { enabled },
      NO_QUEUE,
    )
    .then((r) => r.data)
}

// ── 组管理 ──────────────────────────────────────────────────────────────
export function listGroups(): Promise<ApiEnvelope<AdminGroup[]>> {
  return client.get<ApiEnvelope<AdminGroup[]>>('/admin/groups').then((r) => r.data)
}

export function createGroup(body: GroupCreateBody): Promise<ApiEnvelope<{ group: AdminGroup }>> {
  return client
    .post<ApiEnvelope<{ group: AdminGroup }>>('/admin/groups', body, NO_QUEUE)
    .then((r) => r.data)
}

export function patchGroup(
  id: number,
  body: GroupPatchBody,
): Promise<ApiEnvelope<{ group: AdminGroup }>> {
  return client
    .patch<ApiEnvelope<{ group: AdminGroup }>>(`/admin/groups/${id}`, body, NO_QUEUE)
    .then((r) => r.data)
}

export function setGroupMembers(
  id: number,
  userIds: number[],
): Promise<ApiEnvelope<{ group: AdminGroup }>> {
  return client
    .put<ApiEnvelope<{ group: AdminGroup }>>(
      `/admin/groups/${id}/members`,
      { user_ids: userIds },
      NO_QUEUE,
    )
    .then((r) => r.data)
}

/** 组管理选人：复用用户管理列表（admin/super_admin 的 user:manage 权限）。 */
export function listAdminUsers(): Promise<ApiEnvelope<AdminUserLite[]>> {
  return client.get<ApiEnvelope<AdminUserLite[]>>('/admin/users').then((r) => r.data)
}

// ── 审计查看 ────────────────────────────────────────────────────────────
export function listAudit(params: AuditQuery): Promise<ApiEnvelope<AuditPage>> {
  return client.get<ApiEnvelope<AuditPage>>('/admin/audit', { params }).then((r) => r.data)
}