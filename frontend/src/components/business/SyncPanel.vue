<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import HudSysbar from '@/components/ui/HudSysbar.vue'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import type { HudSegment } from '@/types/hud'
import type { OutboxOp } from '@/types/sync'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { modalEnter, modalLeave } from '@/utils/motion'

/**
 * 同步面板：把「本机还有多少没传上去、哪些被服务端拒了、哪些撞车了」摊开给人看。
 *
 * 设计约束（需求 13、14）：失败与冲突只能由人点「丢弃 / 重试 / 以本地为准 / 以服务端为准」
 * 才消失，代码绝不自动清理——看不见又回不来的数据比报错更危险。
 */
const offline = useOfflineStore()
const open = ref(false)
const busy = ref(false)
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')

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
          服务端有 {{ offline.behind }} 条变更本机尚未应用：M1 才做本地副本与增量应用，
          现在只报差距不推进游标，所以不会抹掉任何变更。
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
          <li v-for="op in lists[tab]" :key="op.client_op_id" class="sync-item">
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
                <button class="btn-glow btn-danger btn-sm" type="button" @click="offline.drop(op)">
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
          {{ offline.conflicts.length }} 条历史冲突记录（含其它设备写入），在数据管理页处理（M1）。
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
