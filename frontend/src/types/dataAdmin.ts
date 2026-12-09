/**
 * 数据管理页类型（M4b-D，对齐 `app/schemas/data_admin.py`）。
 *
 * 字段口径：备份条目带 SHA256 清单标记（`has_manifest=false` 的旧手工备份
 * 不可恢复，前端要如实标注）；审计行 `detail` 服务端已脱敏，前端原样展示。
 */

// ── 备份 / 恢复（§6.1 / §6.2）────────────────────────────────────────────
export interface BackupItem {
  name: string
  size: number
  modified_at: string | null
  created_at: string | null
  sha256: string | null
  app_version: string | null
  alembic_head: string | null
  has_manifest: boolean
}

/** 待应用的恢复（重启后生效）：meta 内容按服务端为准，宽松建模。 */
export interface PendingRestore {
  name?: string
  sha256?: string
  alembic_head?: string | null
  requested_at?: string
  actor_name?: string | null
  size?: number
}

export interface BackupListData {
  items: BackupItem[]
  pending: PendingRestore | null
}

export interface RestoreResult {
  pending: boolean
  restart_required: boolean
  name: string
  alembic_head: string | null
}

// ── 存储占用（§6.4）──────────────────────────────────────────────────────
export interface StorageStats {
  database: {
    file: string
    size: number
    page_count: number
    page_size: number
    wal_size: number
  }
  tables: { name: string; rows: number }[]
  backups: { count: number; total_size: number }
}

// ── 导入（§6.3）──────────────────────────────────────────────────────────
export interface ImportTableStat {
  imported: number
  overwritten: number
  skipped: number
  dropped: number
}

export interface ImportResult {
  mode: string
  report: Record<string, ImportTableStat>
  totals: { imported: number; overwritten: number; skipped: number; dropped: number }
}

// ── 危险区（§6.5）────────────────────────────────────────────────────────
export interface DbResetResult {
  cleared: Record<string, number>
  kept: string[]
}

export interface SecretRotateResult {
  rotated: boolean
  revoked_refresh_tokens: number
}

export interface RegistrationState {
  registration_enabled: boolean
}

// ── 组管理（§6.6）────────────────────────────────────────────────────────
export interface AdminGroupMember {
  user_id: number
  username: string | null
  display_name: string | null
  role_in_group: string
}

export interface AdminGroup {
  id: number
  name: string
  code: string | null
  description: string | null
  is_active: boolean
  leader_id: number | null
  leader_name: string | null
  member_count: number
  members: AdminGroupMember[]
}

export interface GroupCreateBody {
  name: string
  code?: string | null
  description?: string | null
  leader_id?: number | null
}

export interface GroupPatchBody {
  name?: string
  code?: string | null
  description?: string | null
  leader_id?: number | null
  is_active?: boolean
}

/** 组管理选人复用的用户精简形态（GET /admin/users 的子集字段）。 */
export interface AdminUserLite {
  id: number
  username: string
  display_name: string
  role: string
  is_active: boolean
  is_virtual: boolean
}

// ── 审计查看（§6.6）─────────────────────────────────────────────────────
export interface AuditItem {
  id: number
  actor_id: number | null
  actor_name: string | null
  action: string
  target_type: string | null
  target_id: string | null
  result: string
  detail: string | null
  ip: string | null
  created_at: string | null
}

export interface AuditPage {
  items: AuditItem[]
  total: number
  next_cursor: string | null
  page_size: number
}

export interface AuditQuery {
  action?: string
  actor?: string
  result?: string
  from?: string
  to?: string
  cursor?: string
  page_size?: number
}