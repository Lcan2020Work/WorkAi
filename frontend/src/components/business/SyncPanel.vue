<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import HudSysbar from '@/components/ui/HudSysbar.vue'
import { isQueuedError } from '@/api/client'
import { fetchConflictDetail, resolveConflict } from '@/api/sync'
import { updateTask } from '@/api/tasks'
import { useViewMode } from '@/composables/useViewMode'
import { useEntityCacheStore } from '@/stores/entityCache'
import { useOfflineStore } from '@/stores/offline'
import type { HudSegment } from '@/types/hud'
import type { ConflictDetail, OutboxOp } from '@/types/sync'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { modalEnter, modalLeave } from '@/utils/motion'

/**
 * 同步面板：把「本机还有多少没传上去、哪些被服务端拒了、哪些撞车了」摊开给人看。
 *
 * 设计约束（需求 13、14）：失败与冲突只能由人点「丢弃 / 重试 / 以本地为准 / 以服务端为准」
 * 才消失，代码绝不自动清理——看不见又回不来的数据比报错更危险。
 */
const offline = useOfflineStore()
const cache = useEntityCacheStore()
const open = ref(false)
const busy = ref(false)
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')

/* ---------- B6 / TD-15 字段级冲突合并 ---------- */
const expandingOpId = ref<string | null>(null)
const mergeDetail = ref<ConflictDetail | null>(null)
const mergeLoading = ref(false)
const merging = ref(false)
/** 每个差异字段当前选哪边（'local' | 'server'）。 */
const fieldSelections = ref<Record<string, 'local' | 'server'>>({})

/** 不出现在 diff 里的元数据/时间戳字段，用户不需要关心。 */
const META_FIELDS = new Set([
  'id',
  'version',
  'base_version',
  'client_uuid',
  'created_at',
  'updated_at',
  'started_at',
  'ended_at',
  'completed_at',
  'deleted_at',
])

const FIELD_LABELS: Record<string, string> = {
  title: '标题',
  detail: '详情',
  status: '状态',
  priority: '优先级',
  work_date: '工作日期',
  due_date: '截止日期',
  project_id: '项目',
  project: '项目名',
  link: '链接',
  external_ref: '外部引用',
  source: '来源',
  plan_min: '计划分钟',
  spent_min: '专注分钟',
  is_key: '重点',
  sort_order: '排序',
  outcome_flags: '成果标记',
  tags: '标签',
  subtasks: '子任务',
}

function fieldLabel(field: string): string {
  return FIELD_LABELS[field] ?? field
}

function formatFieldValue(_field: string, value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) return value.length ? value.map(String).join('、') : '（空）'
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  return String(value)
}

/** 找与本 outbox 条目对应的服务端冲突行（通过 client_op_id 精确对账）。 */
function findConflict(op: OutboxOp) {
  return offline.conflicts.find((c) => c.client_op_id === op.client_op_id)
}

/** 计算两端差异字段列表。 */
function computeDiff(
  local: Record<string, unknown>,
  server: Record<string, unknown>,
): Array<{ field: string; localVal: unknown; serverVal: unknown }> {
  const result: Array<{ field: string; localVal: unknown; serverVal: unknown }> = []
  for (const [field, localVal] of Object.entries(local)) {
    if (META_FIELDS.has(field)) continue
    const serverVal = server[field]
    if (JSON.stringify(localVal) !== JSON.stringify(serverVal)) {
      result.push({ field, localVal, serverVal })
    }
  }
  return result
}

const currentDiff = computed(() => {
  if (!mergeDetail.value) return []
  return computeDiff(mergeDetail.value.local_patch ?? {}, mergeDetail.value.server_snapshot ?? {})
})

async function startMerge(op: OutboxOp) {
  const sc = findConflict(op)
  if (!sc) return
  expandingOpId.value = op.client_op_id
  mergeLoading.value = true
  mergeDetail.value = null
  fieldSelections.value = {}
  try {
    const detail = await fetchConflictDetail(sc.id)
    mergeDetail.value = detail
    // 初始化：本地有改动的字段默认选本地
    for (const d of computeDiff(detail.local_patch ?? {}, detail.server_snapshot ?? {})) {
      fieldSelections.value[d.field] = 'local'
    }
  } catch {
    expandingOpId.value = null
  } finally {
    mergeLoading.value = false
  }
}

async function confirmMerge(op: OutboxOp) {
  if (!mergeDetail.value) return
  const entityId = op.entity_id
  if (!entityId || entityId <= 0) return
  merging.value = true
  try {
    const local = mergeDetail.value.local_patch ?? {}
    // 只把用户选「本地」的字段下发；选「服务端」的字段无需重写（服务端已是该値）
    const patchToSend: Record<string, unknown> = {}
    for (const [field, side] of Object.entries(fieldSelections.value)) {
      if (side === 'local' && field in local) patchToSend[field] = local[field]
    }
    // base_version: null → 绕过乐观锁：人工合并已确认差异，不需要再锁
    if (Object.keys(patchToSend).length > 0) {
      const updated = await updateTask(
        entityId,
        { ...patchToSend, base_version: null } as Parameters<typeof updateTask>[1],
        crypto.randomUUID(),
      )
      await cache.applyTask(updated)
    }
    await resolveConflict(mergeDetail.value.id, 'merged')
    await offline.drop(op)
    await cache.refreshRow(entityId)
    expandingOpId.value = null
    mergeDetail.value = null
  } catch (err) {
    if (isQueuedError(err)) {
      // 离线兖底：丢弃本地条目，联网后服务端重新对账
      await offline.drop(op)
      expandingOpId.value = null
    }
    // 其他错误留在面板，用户可重试
  } finally {
    merging.value = false
  }
}

function cancelMerge() {
  expandingOpId.value = null
  mergeDetail.value = null
  fieldSelections.value = {}
}

const tabs = [
  { key: 'pending', label: '待同步' },
  { key: 'failed', label: '失败' },
  { key: 'conflict', label: '冲突' },
] as const

type TabKey = (typeof tabs)[number]['key']
const tab = ref<TabKey>('pending')

const lists = computed<Record<TabKey, OutboxOp[]>>(() => ({
  pending: offline.pendingOps,
  failed: offline.failedOps,
  conflict: offline.conflictOps,
}))

const counts = computed<Record<TabKey, number>>(() => ({
  pending: offline.pendingOps.length,
  failed: offline.failedOps.length,
  conflict: offline.conflictOps.length,
}))

const lastSyncText = computed(() =>
  offline.lastSyncAt
    ? new Date(offline.lastSyncAt).toLocaleString('zh-CN', { hour12: false })
    : '尚未同步',
)

/* 驾驶舱灯条延伸：失败/冲突/落后告警 beacon，点击灯直接切 tab / 下达同步 */
const linkOk = computed(() => offline.online && offline.backendUp !== false)
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  {
    key: 'outbox',
    label: `OUTBOX·${counts.value.pending}`,
    tone: counts.value.pending ? 'warn' : undefined,
    action: true,
    title: '查看待同步',
  },
  {
    key: 'fail',
    label: `FAIL·${counts.value.failed}`,
    tone: counts.value.failed ? 'bad' : undefined,
    beacon: counts.value.failed > 0,
    action: true,
    title: '查看失败操作',
  },
  {
    key: 'conf',
    label: `CONF·${counts.value.conflict}`,
    tone: counts.value.conflict ? 'bad' : undefined,
    beacon: counts.value.conflict > 0,
    action: true,
    title: '查看冲突',
  },
  { key: 'cur', label: `CUR·${offline.localCursor}`, title: '本机游标' },
  {
    key: 'lag',
    label: `LAG·${offline.behind}`,
    tone: offline.behind ? 'warn' : undefined,
    title: '服务端领先本机的变更数',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') void syncNow()
  else if (key === 'outbox') tab.value = 'pending'
  else if (key === 'fail') tab.value = 'failed'
  else if (key === 'conf') tab.value = 'conflict'
}

function show() {
  open.value = true
  void offline.refreshState()
}

function close() {
  open.value = false
}

async function syncNow() {
  busy.value = true
  try {
    await offline.flush(true)
    await offline.refreshState()
  } finally {
    busy.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && open.value) close()
}

onMounted(() => {
  window.addEventListener(SYNC_OPEN_EVENT, show)
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener(SYNC_OPEN_EVENT, show)
  window.removeEventListener('keydown', onKeydown)
})

defineExpose({ show })
</script>

<template>
  <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
    <div v-if="open" class="modal-mask" @click.self="close">
      <div class="sync-panel glass-3" role="dialog" aria-label="同步状态">
        <div class="sync-head">
          <div>
            <h3 class="sync-title">同步状态</h3>
            <p class="sync-sub">
              操作先写本机 IndexedDB，联网后按变更集补传；断网、刷新、重启都不丢。
            </p>
          </div>
          <button class="sync-close" type="button" aria-label="关闭" @click="close">✕</button>
        </div>

        <HudSysbar v-if="isCockpit" :segments="sysSegments" @select="onSysSelect" />

        <div class="sync-grid">
          <div class="sync-cell">
            <span class="sync-label">连接</span>
            <span
              :class="[
                'sync-value',
                offline.online && offline.backendUp !== false ? 'text-success' : 'text-warning',
              ]"
            >
              {{
                offline.backendUp === false
                  ? '后端未连接'
                  : offline.online
                    ? '在线'
                    : '离线（本机可继续工作）'
              }}
            </span>
          </div>
          <div class="sync-cell">
            <span class="sync-label">上次同步</span>
            <span class="sync-value">{{ lastSyncText }}</span>
          </div>
          <div class="sync-cell">
            <span class="sync-label">本机游标</span>
            <span class="sync-value">{{ offline.localCursor }}</span>
          </div>
          <div class="sync-cell">
            <span class="sync-label">服务端游标</span>
            <span class="sync-value">
              {{ offline.serverCursor }}
              <span v-if="offline.behind" class="chip due-chip">落后 {{ offline.behind }}</span>
            </span>
          </div>
        </div>

        <div v-if="offline.lastError" class="sync-alert">{{ offline.lastError }}</div>

        <div v-if="offline.behind" class="sync-note">
          服务端有 {{ offline.behind }} 条变更本机尚未收敛：B6
          起增量应用逐条生效，游标只在应用成功后推进，不会跳号。
        </div>

        <div class="segmented sync-tabs">
          <button
            v-for="t in tabs"
            :key="t.key"
            type="button"
            :class="{ active: tab === t.key }"
            @click="tab = t.key"
          >
            {{ t.label }}
            <span v-if="counts[t.key]" class="sync-count">{{ counts[t.key] }}</span>
          </button>
        </div>

        <ul class="sync-list">
          <template v-for="op in lists[tab]" :key="op.client_op_id">
            <li class="sync-item">
              <div class="min-w-0">
                <div class="sync-item-title">{{ op.summary }}</div>
                <div class="sync-item-meta">
                  {{ new Date(op.ts).toLocaleString('zh-CN', { hour12: false }) }}
                  <span v-if="op.attempts">· 已试 {{ op.attempts }} 次</span>
                  <span v-if="op.last_error" class="text-danger">· {{ op.last_error }}</span>
                </div>
              </div>
              <div class="sync-item-actions">
                <template v-if="op.state === 'conflict'">
                  <!-- B6 / TD-15: 仅 update 冲突才有字段级合并 -->
                  <button
                    v-if="op.op === 'update' && op.entity_id && op.entity_id > 0"
                    class="btn-glow btn-ghost btn-sm"
                    type="button"
                    @click="startMerge(op)"
                  >
                    逐字段合并
                  </button>
                  <button
                    class="btn-glow btn-primary btn-sm"
                    type="button"
                    @click="offline.forceLocal(op)"
                  >
                    以本地为准
                  </button>
                  <button
                    class="btn-glow btn-ghost btn-sm"
                    type="button"
                    @click="offline.acceptRemote(op)"
                  >
                    用服务端
                  </button>
                </template>
                <template v-else-if="op.state === 'failed'">
                  <button
                    class="btn-glow btn-primary btn-sm"
                    type="button"
                    @click="offline.retry(op)"
                  >
                    重试
                  </button>
                  <button
                    class="btn-glow btn-danger btn-sm"
                    type="button"
                    @click="offline.drop(op)"
                  >
                    丢弃
                  </button>
                </template>
                <template v-else>
                  <button class="btn-glow btn-ghost btn-sm" type="button" @click="offline.drop(op)">
                    丢弃
                  </button>
                </template>
              </div>
            </li>
            <!-- B6 / TD-15: 内联字段级合并面板 -->
            <li v-if="tab === 'conflict' && expandingOpId === op.client_op_id" class="merge-panel">
              <div v-if="mergeLoading" class="merge-loading">加冲突详情…</div>
              <template v-else-if="mergeDetail">
                <div class="merge-header">
                  <span class="merge-title">逐字段合并</span>
                  <span class="merge-reason">{{
                    mergeDetail.reason === 'version_mismatch'
                      ? '版本冲突（多端同时修改）'
                      : mergeDetail.reason
                  }}</span>
                </div>
                <div v-if="!currentDiff.length" class="merge-empty">两端内容一致，无需合并。</div>
                <table v-else class="merge-table">
                  <thead>
                    <tr>
                      <th>字段</th>
                      <th>本地</th>
                      <th>服务端</th>
                      <th>选择</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="d in currentDiff" :key="d.field">
                      <td class="merge-field">{{ fieldLabel(d.field) }}</td>
                      <td class="merge-val merge-local">
                        {{ formatFieldValue(d.field, d.localVal) }}
                      </td>
                      <td class="merge-val merge-server">
                        {{ formatFieldValue(d.field, d.serverVal) }}
                      </td>
                      <td class="merge-choice">
                        <label class="merge-radio">
                          <input
                            v-model="fieldSelections[d.field]"
                            type="radio"
                            :name="`merge-${op.client_op_id}-${d.field}`"
                            value="local"
                          />
                          本地
                        </label>
                        <label class="merge-radio">
                          <input
                            v-model="fieldSelections[d.field]"
                            type="radio"
                            :name="`merge-${op.client_op_id}-${d.field}`"
                            value="server"
                          />
                          服务端
                        </label>
                      </td>
                    </tr>
                  </tbody>
                </table>
                <div class="merge-actions">
                  <button
                    class="btn-glow btn-primary btn-sm"
                    type="button"
                    :disabled="merging"
                    @click="confirmMerge(op)"
                  >
                    {{ merging ? '合并中…' : '确认合并' }}
                  </button>
                  <button class="btn-glow btn-ghost btn-sm" type="button" @click="cancelMerge">
                    取消
                  </button>
                </div>
              </template>
            </li>
          </template>
          <li v-if="!lists[tab].length" class="sync-empty">
            {{
              tab === 'pending'
                ? '没有待同步的操作'
                : tab === 'failed'
                  ? '没有失败的操作'
                  : '没有待处理的本地冲突'
            }}
          </li>
        </ul>

        <div v-if="offline.conflicts.length && !offline.conflictOps.length" class="sync-note">
          服务端另有
          {{ offline.conflicts.length }}
          条历史冲突记录（含其它设备写入），可切到本面板「冲突」标签逐字段处理。
        </div>

        <div class="sync-foot">
          <button
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="busy"
            @click="syncNow"
          >
            {{ busy ? '同步中…' : '立即同步' }}
          </button>
          <span class="sync-note">离线期间请勿清理浏览器站点数据</span>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
/* B6 / TD-15 字段级合并面板 */
.merge-panel {
  display: block;
  padding: 10px 12px 12px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.1);
  margin: 4px 0 2px;
}
.merge-loading {
  color: var(--text-muted, #888);
  font-size: 0.85rem;
  padding: 6px 0;
}
.merge-header {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}
.merge-title {
  font-weight: 600;
  font-size: 0.9rem;
}
.merge-reason {
  font-size: 0.78rem;
  color: var(--text-muted, #888);
}
.merge-empty {
  font-size: 0.85rem;
  color: var(--text-muted, #888);
  padding: 4px 0;
}
.merge-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.82rem;
  margin-bottom: 10px;
}
.merge-table th {
  text-align: left;
  padding: 3px 6px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  color: var(--text-muted, #888);
  font-weight: 500;
  font-size: 0.78rem;
}
.merge-table td {
  padding: 4px 6px;
  vertical-align: top;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.merge-field {
  white-space: nowrap;
  color: var(--text-muted, #888);
}
.merge-local {
  color: var(--color-accent, #7cc4fa);
}
.merge-server {
  color: var(--color-warning, #f5a623);
}
.merge-choice {
  white-space: nowrap;
}
.merge-radio {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-right: 8px;
  cursor: pointer;
  font-size: 0.8rem;
}
.merge-radio input[type='radio'] {
  accent-color: var(--color-primary, #4f8ef7);
  width: 13px;
  height: 13px;
}
.merge-actions {
  display: flex;
  gap: 8px;
}
</style>
