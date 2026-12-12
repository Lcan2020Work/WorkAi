<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  createBackup,
  createGroup,
  dbReset,
  exportFile,
  fetchStorage,
  getRegistration,
  importJson,
  listAdminUsers,
  listAudit,
  listBackups,
  listGroups,
  patchGroup,
  restoreBackup,
  rotateSecret,
  setGroupMembers,
  toggleRegistration,
} from '@/api/adminData'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useDesktopBridge } from '@/composables/useDesktopBridge'
import { useAuthStore } from '@/stores/auth'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import { prettyDateTime } from '@/utils/date'
import type {
  AdminGroup,
  AdminUserLite,
  AuditItem,
  BackupItem,
  PendingRestore,
  StorageStats,
} from '@/types/dataAdmin'

/**
 * 数据管理（M4b-D，AI助手与数据管理 §6）。
 *
 * 四个常驻区块：备份/恢复（两段式，恢复重启后生效）、导入导出与存储占用、
 * 组管理（§8.2 先建空组再互绑）、审计日志（游标翻页）；危险区仅 super_admin。
 * 纪律：本页所有写动作统一 `__noQueue`（api/adminData.ts）——管理操作绝不进
 * 离线队列，避免联网后自动重放 db:reset / 恢复。
 */
const auth = useAuthStore()
const offline = useOfflineStore()
const toast = useToastStore()
const router = useRouter()
const { bridge, available } = useDesktopBridge()

const role = computed(() => auth.session?.user.role ?? '')
const isSuper = computed(() => role.value === 'super_admin')
const username = computed(() => auth.session?.user.username ?? '')
const linkOk = computed(() => offline.online && offline.backendUp !== false)

type TabKey = 'backup' | 'transfer' | 'groups' | 'audit' | 'danger'
const activeTab = ref<TabKey>('backup')
const tabs = computed(() => {
  const list: { key: TabKey; label: string }[] = [
    { key: 'backup', label: '备份与恢复' },
    { key: 'transfer', label: '导入导出' },
    { key: 'groups', label: '组管理' },
    { key: 'audit', label: '审计日志' },
  ]
  if (isSuper.value) list.push({ key: 'danger', label: '危险区' })
  return list
})

function switchTab(key: TabKey) {
  activeTab.value = key
  if (key === 'backup') void loadBackups()
  else if (key === 'transfer') void loadStorage()
  else if (key === 'groups') void loadGroups()
  else if (key === 'audit') void searchAudit(false)
  else if (key === 'danger') void loadRegistration()
}

function ensureOnline(): boolean {
  if (linkOk.value) return true
  toast.push('管理操作需连接后端（不进离线队列）', 'info')
  return false
}

function formatBytes(size: number): string {
  if (!size) return '0 B'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

// ── 备份 / 恢复 ────────────────────────────────────────────────────────
const backups = ref<BackupItem[]>([])
const pending = ref<PendingRestore | null>(null)
const backupsLoading = ref(false)
const backupBusy = ref(false)

async function loadBackups() {
  if (backupsLoading.value || !linkOk.value) return
  backupsLoading.value = true
  try {
    const envelope = await listBackups()
    backups.value = envelope.data?.items ?? []
    pending.value = envelope.data?.pending ?? null
  } catch (err) {
    toast.pushError(err, '备份列表加载失败')
  } finally {
    backupsLoading.value = false
  }
}

async function onBackup() {
  if (!ensureOnline() || backupBusy.value) return
  backupBusy.value = true
  try {
    const envelope = await createBackup()
    toast.push(`备份完成：${envelope.data?.name ?? ''}（含 SHA256 清单）`, 'success')
    await loadBackups()
  } catch (err) {
    toast.pushError(err, '备份失败')
  } finally {
    backupBusy.value = false
  }
}

async function onRestore(item: BackupItem) {
  if (!ensureOnline()) return
  if (!item.has_manifest) {
    toast.push('该备份缺少 SHA256 清单（非系统生成），不允许恢复', 'danger')
    return
  }
  if (!window.confirm(`确定恢复「${item.name}」？\n\n恢复会覆盖当前数据，并在重启后端服务后生效。`)) {
    return
  }
  try {
    const envelope = await restoreBackup(item.name)
    toast.push(
      envelope.data?.restart_required
        ? '已安排恢复：重启后端服务后自动应用（当前数据暂不变）'
        : '已安排恢复',
      'success',
    )
    await loadBackups()
  } catch (err) {
    toast.pushError(err, '恢复安排失败')
  }
}

// ── 存储 / 导出 / 导入 ─────────────────────────────────────────────────
const CSV_TABLES = [
  'projects',
  'tasks',
  'captures',
  'materials',
  'events',
  'reviews',
  'documents',
  'experience',
]
const storage = ref<StorageStats | null>(null)
const storageLoading = ref(false)
const exportBusy = ref(false)
const csvTable = ref('tasks')
const importMode = ref<'merge' | 'overwrite'>('merge')
const importBusy = ref(false)
const importFileName = ref('')
const importPayload = ref<unknown>(null)

async function loadStorage() {
  if (storageLoading.value || !linkOk.value) return
  storageLoading.value = true
  try {
    const envelope = await fetchStorage()
    storage.value = envelope.data ?? null
  } catch (err) {
    toast.pushError(err, '存储占用加载失败')
  } finally {
    storageLoading.value = false
  }
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function stamp(): string {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
}

async function onExportJson() {
  if (!ensureOnline() || exportBusy.value) return
  exportBusy.value = true
  try {
    const blob = await exportFile('json')
    downloadBlob(blob, `workai-export-${stamp()}.json`)
    toast.push('全量 JSON 已导出（八张主表）', 'success')
  } catch (err) {
    toast.pushError(err, '导出失败')
  } finally {
    exportBusy.value = false
  }
}

async function onExportCsv() {
  if (!ensureOnline() || exportBusy.value) return
  exportBusy.value = true
  try {
    const blob = await exportFile('csv', csvTable.value)
    downloadBlob(blob, `workai-${csvTable.value}-${stamp()}.csv`)
    toast.push(`CSV 已导出：${csvTable.value}`, 'success')
  } catch (err) {
    toast.pushError(err, 'CSV 导出失败')
  } finally {
    exportBusy.value = false
  }
}

async function onPickFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    const text = await file.text()
    importPayload.value = JSON.parse(text)
    importFileName.value = file.name
    toast.push(`已读取：${file.name}（选择模式后点「开始导入」）`, 'info')
  } catch {
    importPayload.value = null
    importFileName.value = ''
    toast.push('不是有效的 JSON 文件', 'danger')
  }
}

async function onImport() {
  if (!ensureOnline() || importBusy.value) return
  if (importPayload.value === null) {
    toast.push('请先选择导出的 JSON 文件', 'info')
    return
  }
  const label = importMode.value === 'merge' ? '跳过已存在（按 id）' : '整行覆盖已存在（按 id）'
  if (!window.confirm(`按「${label}」导入 ${importFileName.value}？`)) return
  importBusy.value = true
  try {
    const envelope = await importJson(importPayload.value, importMode.value)
    const totals = envelope.data?.totals
    toast.push(
      totals
        ? `导入完成：新增 ${totals.imported} / 覆盖 ${totals.overwritten} / 跳过 ${totals.skipped} / 丢弃 ${totals.dropped}`
        : '导入完成',
      'success',
    )
    importPayload.value = null
    importFileName.value = ''
    await loadStorage()
  } catch (err) {
    toast.pushError(err, '导入失败')
  } finally {
    importBusy.value = false
  }
}

// ── 组管理 ─────────────────────────────────────────────────────────────
const groups = ref<AdminGroup[]>([])
const users = ref<AdminUserLite[]>([])
const groupsLoading = ref(false)
const groupBusy = ref(false)
const newGroup = reactive({ name: '', code: '', description: '' })
const editingGroupId = ref<number | null>(null)
const draftLeader = ref<number | null>(null)
const draftMembers = ref<number[]>([])

const selectableUsers = computed(() =>
  users.value.filter((u) => !u.is_virtual && u.is_active),
)

async function loadGroups() {
  if (groupsLoading.value || !linkOk.value) return
  groupsLoading.value = true
  try {
    const [groupsEnvelope, usersEnvelope] = await Promise.all([listGroups(), listAdminUsers()])
    groups.value = groupsEnvelope.data ?? []
    users.value = usersEnvelope.data ?? []
  } catch (err) {
    toast.pushError(err, '组列表加载失败')
  } finally {
    groupsLoading.value = false
  }
}

async function onCreateGroup() {
  if (!ensureOnline() || groupBusy.value) return
  const name = newGroup.name.trim()
  if (!name) {
    toast.push('组名不能为空', 'info')
    return
  }
  groupBusy.value = true
  try {
    await createGroup({
      name,
      code: newGroup.code.trim() || null,
      description: newGroup.description.trim() || null,
    })
    toast.push(`已创建组：${name}（组长可在下方绑定）`, 'success')
    newGroup.name = ''
    newGroup.code = ''
    newGroup.description = ''
    await loadGroups()
  } catch (err) {
    toast.pushError(err, '建组失败')
  } finally {
    groupBusy.value = false
  }
}

function startEdit(group: AdminGroup) {
  editingGroupId.value = group.id
  draftLeader.value = group.leader_id
  draftMembers.value = group.members.map((m) => m.user_id)
}

function cancelEdit() {
  editingGroupId.value = null
  draftLeader.value = null
  draftMembers.value = []
}

function toggleMember(userId: number) {
  draftMembers.value = draftMembers.value.includes(userId)
    ? draftMembers.value.filter((id) => id !== userId)
    : [...draftMembers.value, userId]
}

async function onSaveGroup(group: AdminGroup) {
  if (!ensureOnline() || groupBusy.value) return
  groupBusy.value = true
  try {
    await patchGroup(group.id, { leader_id: draftLeader.value })
    await setGroupMembers(group.id, draftMembers.value)
    toast.push(`已保存组：${group.name}`, 'success')
    cancelEdit()
    await loadGroups()
  } catch (err) {
    toast.pushError(err, '保存组失败')
  } finally {
    groupBusy.value = false
  }
}

// ── 审计日志 ───────────────────────────────────────────────────────────
const auditItems = ref<AuditItem[]>([])
const auditTotal = ref(0)
const auditCursor = ref<string | null>(null)
const auditLoading = ref(false)
const auditFilter = reactive({ action: '', actor: '', result: '', from: '', to: '' })

async function searchAudit(more: boolean) {
  if (auditLoading.value || !linkOk.value) return
  auditLoading.value = true
  try {
    const envelope = await listAudit({
      action: auditFilter.action.trim() || undefined,
      actor: auditFilter.actor.trim() || undefined,
      result: auditFilter.result || undefined,
      from: auditFilter.from || undefined,
      to: auditFilter.to || undefined,
      cursor: more ? (auditCursor.value ?? undefined) : undefined,
      page_size: 30,
    })
    const page = envelope.data
    auditItems.value = more ? [...auditItems.value, ...(page?.items ?? [])] : (page?.items ?? [])
    auditTotal.value = page?.total ?? 0
    auditCursor.value = page?.next_cursor ?? null
  } catch (err) {
    toast.pushError(err, '审计查询失败')
  } finally {
    auditLoading.value = false
  }
}

function resultTone(result: string): string {
  if (result === 'denied') return 'tone-amber'
  if (result === 'error') return 'tone-rose'
  return 'tone-emerald'
}

// ── 危险区（仅 super_admin）────────────────────────────────────────────
const dangerConfirm = ref('')
const dangerBusy = ref(false)
const registration = ref<boolean | null>(null)
const registrationBusy = ref(false)

const resetArmed = computed(
  () => dangerConfirm.value.trim() !== '' && dangerConfirm.value.trim() === username.value,
)

async function loadRegistration() {
  if (!isSuper.value || !linkOk.value) return
  try {
    const envelope = await getRegistration()
    registration.value = envelope.data?.registration_enabled ?? null
  } catch (err) {
    toast.pushError(err, '注册开关读取失败')
  }
}

/** TD-45：db:reset 后后端 file_roots 已清空，桌面端同步清本机白名单（best-effort）。
 * 逐根 `roots:remove`，主进程一并删除该根的扫描缓存；Web/APP 形态为 no-op。 */
async function clearBridgeRoots(): Promise<number> {
  const b = bridge
  if (!b) return 0
  const listed = await b.roots.list().catch(() => null)
  if (!listed?.ok) return 0
  let removed = 0
  for (const root of listed.roots) {
    const res = await b.roots.remove(root.id).catch(() => null)
    if (res?.ok) removed += 1
  }
  return removed
}

async function onDbReset() {
  if (!ensureOnline() || dangerBusy.value) return
  if (!resetArmed.value) {
    toast.push('请输入当前账号用户名以确认重置', 'info')
    return
  }
  if (
    !window.confirm(
      'db:reset 将清空全部业务数据（任务/项目/复盘/资料等）。\n' +
        '仅保留用户、会话、审计与配置。此操作不可撤销（除非用备份恢复）。继续？',
    )
  ) {
    return
  }
  dangerBusy.value = true
  try {
    const envelope = await dbReset(dangerConfirm.value.trim())
    const cleared = envelope.data?.cleared ?? {}
    const rows = Object.values(cleared).reduce((sum, n) => sum + n, 0)
    // TD-45：两侧一致——后端业务表清空后，桌面端不再指向已无副本的目录
    const removedRoots = await clearBridgeRoots()
    const bridgeNote = available ? `；已清桌面端目录登记 ${removedRoots} 个` : ''
    toast.push(`已清空 ${rows} 行业务数据（${Object.keys(cleared).length} 张表）${bridgeNote}`, 'success')
    dangerConfirm.value = ''
  } catch (err) {
    toast.pushError(err, '重置失败')
  } finally {
    dangerBusy.value = false
  }
}

async function onRotateSecret() {
  if (!ensureOnline() || dangerBusy.value) return
  if (
    !window.confirm(
      '轮换 JWT 密钥后：全部设备的所有会话立即失效，所有人（包括你）需要重新登录。继续？',
    )
  ) {
    return
  }
  dangerBusy.value = true
  try {
    const envelope = await rotateSecret()
    toast.push(
      `密钥已轮换，撤销 ${envelope.data?.revoked_refresh_tokens ?? 0} 个 refresh 会话；请重新登录`,
      'success',
    )
    await auth.logout()
    await router.replace('/login')
  } catch (err) {
    toast.pushError(err, '密钥轮换失败')
  } finally {
    dangerBusy.value = false
  }
}

async function onToggleRegistration() {
  if (!ensureOnline() || registrationBusy.value || registration.value === null) return
  registrationBusy.value = true
  try {
    const envelope = await toggleRegistration(!registration.value)
    registration.value = envelope.data?.registration_enabled ?? null
    toast.push(registration.value ? '已开启注册' : '已关闭注册', 'success')
  } catch (err) {
    toast.pushError(err, '注册开关切换失败')
  } finally {
    registrationBusy.value = false
  }
}

onMounted(() => {
  void loadBackups()
})
</script>

<template>
  <div class="flex flex-col gap-6">
    <!-- 头部：说明 + 页签 -->
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <div>
          <h3 class="m-0 text-base font-semibold">数据管理</h3>
          <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
            备份 = SQLite 快照 + SHA256 清单（自动保留 14 份）；恢复为两段式，重启后端后生效。
            危险操作仅超级管理员可见，且不进离线队列。
          </p>
        </div>
      </div>
      <div class="mt-4 flex flex-wrap gap-2">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="btn-glow btn-sm"
          :class="activeTab === tab.key ? 'btn-primary' : 'btn-ghost'"
          @click="switchTab(tab.key)"
        >
          {{ tab.label }}
        </button>
      </div>
      <p v-if="!linkOk" class="m-0 mt-3 text-xs text-[var(--warning)]">
        当前离线：管理操作需连接后端（备份/恢复/组管理/审计不进离线协议）。
      </p>
    </GlassCard>

    <!-- 备份与恢复 -->
    <template v-if="activeTab === 'backup'">
      <GlassCard v-if="pending" :level="2" class="border-l-4 border-[var(--warning)] p-4">
        <p class="m-0 text-sm font-semibold">已安排恢复：{{ pending.name ?? '（未知备份）' }}</p>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          重启后端服务后自动应用（先备份当前库为 pre-restore-*，再替换；失败自动回退）。
          申请人 {{ pending.actor_name ?? '—' }} · {{ pending.requested_at ?? '' }}
        </p>
      </GlassCard>

      <GlassCard :level="2" class="p-5">
        <div class="flex flex-wrap items-center gap-3">
          <h4 class="m-0 text-sm font-semibold">备份列表</h4>
          <span class="status-badge tone-slate">{{ backups.length }} 份</span>
          <div class="ml-auto flex gap-2">
            <button
              class="btn-glow btn-primary btn-sm"
              type="button"
              :disabled="backupBusy || !linkOk"
              @click="onBackup"
            >
              {{ backupBusy ? '备份中…' : '立即备份' }}
            </button>
            <button
              class="btn-glow btn-ghost btn-sm"
              type="button"
              :disabled="backupsLoading || !linkOk"
              @click="loadBackups"
            >
              刷新
            </button>
          </div>
        </div>

        <div v-if="backupsLoading && !backups.length" class="mt-4">
          <Skeleton height="20px" />
        </div>
        <div v-else-if="!backups.length" class="empty-state mt-4">
          <p class="m-0">还没有备份</p>
          <p class="m-0 text-xs">点「立即备份」生成第一份（计划任务也会每日自动备份）。</p>
        </div>
        <div v-else class="mt-4 overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="text-[var(--text-muted)]">
              <tr class="border-b border-[var(--border)]">
                <th class="py-2 pr-3 font-medium">文件名</th>
                <th class="py-2 pr-3 font-medium">大小</th>
                <th class="py-2 pr-3 font-medium">创建时间</th>
                <th class="py-2 pr-3 font-medium">版本 / 迁移</th>
                <th class="py-2 pr-3 font-medium">清单</th>
                <th class="py-2 font-medium">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in backups"
                :key="item.name"
                class="border-b border-[var(--border)] last:border-0"
              >
                <td class="py-2 pr-3 font-mono">{{ item.name }}</td>
                <td class="py-2 pr-3">{{ formatBytes(item.size) }}</td>
                <td class="py-2 pr-3">
                  {{ item.created_at ? prettyDateTime(item.created_at) : '—' }}
                </td>
                <td class="py-2 pr-3">
                  {{ item.app_version ?? '—' }} / {{ item.alembic_head ?? '—' }}
                </td>
                <td class="py-2 pr-3">
                  <span
                    class="status-badge"
                    :class="item.has_manifest ? 'tone-emerald' : 'tone-amber'"
                  >
                    {{ item.has_manifest ? 'SHA256 ✓' : '缺清单 · 不可恢复' }}
                  </span>
                </td>
                <td class="py-2">
                  <button
                    class="btn-glow btn-sm"
                    :class="item.has_manifest ? 'btn-ghost' : 'btn-ghost opacity-40'"
                    type="button"
                    :disabled="!item.has_manifest || !linkOk"
                    @click="onRestore(item)"
                  >
                    恢复
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </GlassCard>
    </template>

    <!-- 导入导出 -->
    <template v-else-if="activeTab === 'transfer'">
      <GlassCard :level="2" class="p-5">
        <div class="flex items-center gap-3">
          <h4 class="m-0 text-sm font-semibold">存储占用</h4>
          <button
            class="btn-glow btn-ghost btn-sm ml-auto"
            type="button"
            :disabled="storageLoading || !linkOk"
            @click="loadStorage"
          >
            刷新
          </button>
        </div>
        <div v-if="storageLoading && !storage"><Skeleton height="16px" /></div>
        <template v-else-if="storage">
          <div class="mt-3 flex flex-wrap gap-2 text-xs">
            <span class="status-badge tone-slate">
              主库 {{ formatBytes(storage.database.size) }}
            </span>
            <span class="status-badge tone-slate">
              {{ storage.database.page_count }} 页 × {{ storage.database.page_size }} B
            </span>
            <span class="status-badge tone-slate">WAL {{ formatBytes(storage.database.wal_size) }}</span>
            <span class="status-badge tone-cyan">
              备份 {{ storage.backups.count }} 份 / {{ formatBytes(storage.backups.total_size) }}
            </span>
          </div>
          <div class="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-3 xl:grid-cols-4">
            <div
              v-for="table in storage.tables.slice(0, 12)"
              :key="table.name"
              class="flex items-center justify-between border-b border-[var(--border)] py-1"
            >
              <span class="text-[var(--text-muted)]">{{ table.name }}</span>
              <span>{{ table.rows >= 0 ? table.rows : '—' }}</span>
            </div>
          </div>
        </template>
      </GlassCard>

      <GlassCard :level="2" class="p-5">
        <h4 class="m-0 text-sm font-semibold">导出</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          JSON 全量含八张主表（项目/任务/灵感/资料/日程/复盘/文档/经验）；CSV 单表只出不进。
        </p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <button
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="exportBusy || !linkOk"
            @click="onExportJson"
          >
            导出全量 JSON
          </button>
          <select v-model="csvTable" class="field-input" aria-label="CSV 表名">
            <option v-for="name in CSV_TABLES" :key="name" :value="name">{{ name }}</option>
          </select>
          <button
            class="btn-glow btn-ghost btn-sm"
            type="button"
            :disabled="exportBusy || !linkOk"
            @click="onExportCsv"
          >
            导出 CSV
          </button>
        </div>
      </GlassCard>

      <GlassCard :level="2" class="p-5">
        <h4 class="m-0 text-sm font-semibold">导入</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          仅接受本系统导出的 JSON（schema_version=1）。按主键 id 合并：merge 跳过已存在行，
          overwrite 整行覆盖；原归属人不存在时归当前导入者。
        </p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <label class="btn-glow btn-ghost btn-sm cursor-pointer">
            选择 JSON 文件
            <input type="file" accept=".json,application/json" class="hidden" @change="onPickFile" />
          </label>
          <span v-if="importFileName" class="status-badge tone-cyan">{{ importFileName }}</span>
          <select v-model="importMode" class="field-input" aria-label="导入模式">
            <option value="merge">merge · 跳过已存在</option>
            <option value="overwrite">overwrite · 整行覆盖</option>
          </select>
          <button
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="importBusy || !linkOk || importPayload === null"
            @click="onImport"
          >
            {{ importBusy ? '导入中…' : '开始导入' }}
          </button>
        </div>
        <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
          导入不更新搜索索引：导入后请到「全局搜索」页点一次重建索引。
        </p>
      </GlassCard>
    </template>

    <!-- 组管理 -->
    <template v-else-if="activeTab === 'groups'">
      <GlassCard :level="2" class="p-5">
        <h4 class="m-0 text-sm font-semibold">新建组</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          先建空组、再在下方绑定组长与成员（§8.2 无环约定，避开「组长必须先属于组」的循环依赖）。
        </p>
        <div class="mt-3 grid gap-2 sm:grid-cols-3">
          <input v-model="newGroup.name" class="field-input" placeholder="组名（必填）" />
          <input v-model="newGroup.code" class="field-input" placeholder="组代码（可选）" />
          <input v-model="newGroup.description" class="field-input" placeholder="描述（可选）" />
        </div>
        <button
          class="btn-glow btn-primary btn-sm mt-3"
          type="button"
          :disabled="groupBusy || !linkOk"
          @click="onCreateGroup"
        >
          创建
        </button>
      </GlassCard>

      <GlassCard v-if="groupsLoading && !groups.length" :level="2" class="p-6">
        <Skeleton height="18px" />
      </GlassCard>
      <div v-else class="grid gap-4 lg:grid-cols-2">
        <GlassCard v-for="group in groups" :key="group.id" :level="2" class="p-5">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-sm font-semibold">{{ group.name }}</span>
            <span v-if="group.code" class="status-badge tone-slate">{{ group.code }}</span>
            <span class="status-badge tone-cyan">{{ group.member_count }} 人</span>
            <span v-if="!group.is_active" class="status-badge tone-amber">已停用</span>
            <button
              class="btn-glow btn-ghost btn-sm ml-auto"
              type="button"
              :disabled="!linkOk"
              @click="editingGroupId === group.id ? cancelEdit() : startEdit(group)"
            >
              {{ editingGroupId === group.id ? '收起' : '编辑' }}
            </button>
          </div>
          <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
            组长：{{ group.leader_name ?? '未设置' }}
            <span v-if="group.description"> · {{ group.description }}</span>
          </p>
          <div class="mt-2 flex flex-wrap gap-1 text-xs">
            <span
              v-for="member in group.members"
              :key="member.user_id"
              class="status-badge tone-slate"
            >
              {{ member.display_name ?? member.username ?? member.user_id }}
            </span>
            <span v-if="!group.members.length" class="text-[var(--text-muted)]">暂无成员</span>
          </div>

          <div v-if="editingGroupId === group.id" class="mt-3 border-t border-[var(--border)] pt-3">
            <label class="field-label">组长</label>
            <select v-model="draftLeader" class="field-input w-full">
              <option :value="null">未设置</option>
              <option v-for="user in selectableUsers" :key="user.id" :value="user.id">
                {{ user.display_name || user.username }}（{{ user.username }} · {{ user.role }}）
              </option>
            </select>
            <label class="field-label mt-2">成员（全量替换）</label>
            <div class="max-h-44 overflow-y-auto rounded-lg border border-[var(--border)] p-2">
              <label
                v-for="user in selectableUsers"
                :key="user.id"
                class="flex cursor-pointer items-center gap-2 py-0.5 text-xs"
              >
                <input
                  type="checkbox"
                  :checked="draftMembers.includes(user.id)"
                  @change="toggleMember(user.id)"
                />
                <span>{{ user.display_name || user.username }}</span>
                <span class="text-[var(--text-muted)]">@{{ user.username }}</span>
              </label>
              <p v-if="!selectableUsers.length" class="m-0 text-xs text-[var(--text-muted)]">
                没有可加入的启用账号（虚拟账号不参与组管理）。
              </p>
            </div>
            <div class="mt-3 flex gap-2">
              <button
                class="btn-glow btn-primary btn-sm"
                type="button"
                :disabled="groupBusy || !linkOk"
                @click="onSaveGroup(group)"
              >
                保存
              </button>
              <button class="btn-glow btn-ghost btn-sm" type="button" @click="cancelEdit">
                取消
              </button>
            </div>
          </div>
        </GlassCard>
      </div>
    </template>

    <!-- 审计日志 -->
    <template v-else-if="activeTab === 'audit'">
      <GlassCard :level="2" class="p-5">
        <div class="flex flex-wrap items-end gap-2">
          <div>
            <label class="field-label">动作前缀</label>
            <input v-model="auditFilter.action" class="field-input" placeholder="如 backup" />
          </div>
          <div>
            <label class="field-label">操作人</label>
            <input v-model="auditFilter.actor" class="field-input" placeholder="用户名模糊" />
          </div>
          <div>
            <label class="field-label">结果</label>
            <select v-model="auditFilter.result" class="field-input">
              <option value="">全部</option>
              <option value="ok">ok</option>
              <option value="denied">denied</option>
              <option value="error">error</option>
            </select>
          </div>
          <div>
            <label class="field-label">从</label>
            <input v-model="auditFilter.from" type="date" class="field-input" />
          </div>
          <div>
            <label class="field-label">至</label>
            <input v-model="auditFilter.to" type="date" class="field-input" />
          </div>
          <button
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="auditLoading || !linkOk"
            @click="searchAudit(false)"
          >
            查询
          </button>
        </div>

        <div class="mt-3 flex items-center gap-2 text-xs text-[var(--text-muted)]">
          <span class="status-badge tone-slate">共 {{ auditTotal }} 条</span>
          <span>倒序 · 每次 30 条</span>
        </div>

        <div v-if="auditLoading && !auditItems.length" class="mt-3">
          <Skeleton height="18px" />
        </div>
        <div v-else-if="!auditItems.length" class="empty-state mt-3">
          <p class="m-0">没有符合条件的审计记录</p>
        </div>
        <div v-else class="mt-3 overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="text-[var(--text-muted)]">
              <tr class="border-b border-[var(--border)]">
                <th class="py-2 pr-3 font-medium">时间</th>
                <th class="py-2 pr-3 font-medium">操作人</th>
                <th class="py-2 pr-3 font-medium">动作</th>
                <th class="py-2 pr-3 font-medium">结果</th>
                <th class="py-2 pr-3 font-medium">目标</th>
                <th class="py-2 font-medium">详情</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in auditItems"
                :key="item.id"
                class="border-b border-[var(--border)] last:border-0"
              >
                <td class="whitespace-nowrap py-2 pr-3">
                  {{ item.created_at ? prettyDateTime(item.created_at) : '—' }}
                </td>
                <td class="py-2 pr-3">{{ item.actor_name ?? '—' }}</td>
                <td class="py-2 pr-3 font-mono">{{ item.action }}</td>
                <td class="py-2 pr-3">
                  <span class="status-badge" :class="resultTone(item.result)">{{ item.result }}</span>
                </td>
                <td class="py-2 pr-3">{{ item.target_type ?? '—' }} {{ item.target_id ?? '' }}</td>
                <td class="max-w-[320px] truncate py-2" :title="item.detail ?? ''">
                  {{ item.detail ?? '—' }}
                </td>
              </tr>
            </tbody>
          </table>
          <button
            v-if="auditCursor"
            class="btn-glow btn-ghost btn-sm mt-3"
            type="button"
            :disabled="auditLoading"
            @click="searchAudit(true)"
          >
            {{ auditLoading ? '加载中…' : '加载更多' }}
          </button>
        </div>
      </GlassCard>
    </template>

    <!-- 危险区（仅 super_admin） -->
    <template v-else-if="activeTab === 'danger' && isSuper">
      <GlassCard :level="2" class="border-l-4 border-[var(--danger)] p-5">
        <h4 class="m-0 text-sm font-semibold text-[var(--danger)]">清空业务数据（db:reset）</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          清空任务/项目/复盘/资料等全部业务表；保留用户、会话、审计与配置。执行前必须：
          ① 今日已有备份；② 输入当前账号用户名确认（{{ username }}）。
        </p>
        <div class="mt-3 flex flex-wrap items-center gap-2">
          <input
            v-model="dangerConfirm"
            class="field-input"
            :placeholder="`输入 ${username} 以确认`"
            :disabled="dangerBusy || !linkOk"
          />
          <button
            class="btn-glow btn-sm"
            :class="resetArmed ? 'btn-danger' : 'btn-ghost opacity-50'"
            type="button"
            :disabled="dangerBusy || !linkOk || !resetArmed"
            @click="onDbReset"
          >
            {{ dangerBusy ? '执行中…' : '执行重置' }}
          </button>
        </div>
      </GlassCard>

      <GlassCard :level="2" class="border-l-4 border-[var(--danger)] p-5">
        <h4 class="m-0 text-sm font-semibold text-[var(--danger)]">轮换 JWT 密钥</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          生成新签名密钥并撤销全部 refresh 会话：所有设备（包括你）需重新登录。
          旧 access token 立即失效。
        </p>
        <button
          class="btn-glow btn-danger btn-sm mt-3"
          type="button"
          :disabled="dangerBusy || !linkOk"
          @click="onRotateSecret"
        >
          轮换密钥
        </button>
      </GlassCard>

      <GlassCard :level="2" class="p-5">
        <h4 class="m-0 text-sm font-semibold">注册开关</h4>
        <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
          当前：{{ registration === null ? '读取中…' : registration ? '已开启' : '已关闭' }}（内网工具默认关闭）
        </p>
        <button
          class="btn-glow btn-ghost btn-sm mt-3"
          type="button"
          :disabled="registrationBusy || !linkOk || registration === null"
          @click="onToggleRegistration"
        >
          {{ registration ? '关闭注册' : '开启注册' }}
        </button>
      </GlassCard>
    </template>
  </div>
</template>