<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import Segmented from '@/components/ui/Segmented.vue'
import SigScope from '@/components/ui/SigScope.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { isQueuedError } from '@/api/client'
import { flagOutcome, listTasks } from '@/api/tasks'
import { usePageKeys } from '@/composables/useCockpitKeys'
import { useReveal } from '@/composables/useReveal'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import { useOverviewStore } from '@/stores/overview'
import { useToastStore } from '@/stores/toast'
import type { HudSegment, ScopeItem } from '@/types/hud'
import type { OutcomeKind, Task } from '@/types/task'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { todayStr } from '@/utils/date'
import { fadeEnter, fadeLeave } from '@/utils/motion'
import {
  hasAnyFlag,
  OUTCOME_KIND_LIST,
  OUTCOME_LABELS,
  TASK_STATUS_META,
} from '@/utils/taskMeta'

/**
 * 工作成果页（M1 B1）：把首屏成果卡的「标记一条今天的工作成果」从断头路变成真入口。
 *
 * 数据源是 `/tasks?work_date=<日>`——与成果卡 `outcome_projection` 的谓词
 * （`work_date == today`、不看 status）**完全同口径**，所以本页带标记行数与卡片
 * counts 求和应当相等（§八.2 锚点 4）。刻意不按 done 过滤：D-3 只认显式标记，
 * 一条 `todo` 也可以先标「汇报」。
 *
 * 写入口唯一走 `flagOutcome()`，它是**整体覆盖** `outcome_flags`：必须传合并后的
 * 完整对象，传 `{report:true}` 会把已有 `customer:true` 清掉（api/tasks.ts 顶注）。
 */
const toast = useToastStore()
const offline = useOfflineStore()
const ov = useOverviewStore()
const { mode: viewMode } = useViewMode()
const isCockpit = computed(() => viewMode.value === 'cockpit')

const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)

type Scope = 'all' | 'flagged' | 'unflagged'
const scope = ref<Scope>('all')
const scopeOptions: { value: Scope; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'flagged', label: '已打标' },
  { value: 'unflagged', label: '未打标' },
]

/** 默认吃服务端快照日（§五.4：前端不得用 new Date() 另取「今天」）。 */
const date = ref(ov.snapDate ?? todayStr())
const dateTouched = ref(false)
const rows = ref<Task[]>([])
const total = ref(0)
const loading = ref(false)
const savingId = ref<number | null>(null)
/** 离线入队的行：标记未生效，禁用 chips 防二次 toggle 造成 base_version 过期。 */
const pendingIds = ref<number[]>([])

async function load() {
  loading.value = true
  try {
    const page = await listTasks({ work_date: date.value, size: 200 })
    rows.value = page.items
    total.value = page.total
    pendingIds.value = []
  } catch (err) {
    toast.push(err instanceof Error ? err.message : '加载失败', 'danger')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  // 拉一次快照以校准「今天」；用户没手动改过日期时才跟随服务端基准日
  await ov.refresh()
  if (!dateTouched.value && ov.snapDate) date.value = ov.snapDate
  await load()
})
watch(date, () => {
  dateTouched.value = true
  void load()
})

const visibleRows = computed(() => {
  if (scope.value === 'flagged') return rows.value.filter((r) => hasAnyFlag(r.outcome_flags))
  if (scope.value === 'unflagged') return rows.value.filter((r) => !hasAnyFlag(r.outcome_flags))
  return rows.value
})
const flaggedCount = computed(() => rows.value.filter((r) => hasAnyFlag(r.outcome_flags)).length)
const truncated = computed(() => total.value > rows.value.length)

const kindCounts = computed<Record<OutcomeKind, number>>(() => {
  const acc = { report: 0, material: 0, content: 0, customer: 0, experience: 0 }
  for (const r of rows.value)
    for (const k of OUTCOME_KIND_LIST) if (r.outcome_flags?.[k]) acc[k] += 1
  return acc
})

const scopeItems = computed<ScopeItem[]>(() =>
  OUTCOME_KIND_LIST.map((k) => ({
    key: k,
    label: OUTCOME_LABELS[k],
    tone: 'primary',
    count: kindCounts.value[k],
  })),
)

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
  { key: 'rec', label: `REC·${rows.value.length}`, title: '当日任务条数' },
  {
    key: 'flag',
    label: `FLAG·${flaggedCount.value}`,
    tone: flaggedCount.value ? 'ok' : undefined,
    title: '已打标条数（与首屏成果卡同口径）',
  },
  {
    key: 'outbox',
    label: `OUTBOX·${offline.pending}`,
    tone: offline.pending ? 'warn' : undefined,
    action: true,
    title: '打开同步面板',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') void offline.flush(true).then(() => offline.refreshState())
  else if (key === 'outbox') window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
}

usePageKeys({
  '1': () => {
    scope.value = 'all'
  },
  '2': () => {
    scope.value = 'flagged'
  },
  '3': () => {
    scope.value = 'unflagged'
  },
})

function isOn(row: Task, kind: OutcomeKind): boolean {
  return Boolean(row.outcome_flags?.[kind])
}

async function toggle(row: Task, kind: OutcomeKind) {
  if (savingId.value !== null || pendingIds.value.includes(row.id)) return
  const next = !isOn(row, kind)
  // 整体覆盖：合并现有 flags 再翻转目标键，绝不只传单个键
  const merged = { ...(row.outcome_flags ?? {}), [kind]: next }
  savingId.value = row.id
  try {
    const updated = await flagOutcome(
      row.id,
      merged,
      row.version,
      `flag-${row.id}-${kind}-${next ? 1 : 0}-${Date.now()}`,
    )
    if (updated) {
      rows.value = rows.value.map((r) => (r.id === updated.id ? updated : r))
      toast.push(next ? `已标记「${OUTCOME_LABELS[kind]}」` : `已取消「${OUTCOME_LABELS[kind]}」`, 'info')
      // 让首屏成果卡下次进入时就是新数（store 持有唯一快照）
      void ov.refresh()
    } else {
      await load()
    }
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已提示入队；这里只把行标记为待同步，不改本地 flags（TD-13 无 optimistic 缓存）
      pendingIds.value = [...pendingIds.value, row.id]
    } else if ((err as { response?: { status?: number } })?.response?.status === 409) {
      toast.pushError(err, '版本冲突，已刷新列表')
      await load()
    } else {
      toast.pushError(err, '打标失败')
    }
  } finally {
    savingId.value = null
  }
}
</script>

<template>
  <div ref="pageEl" class="flex flex-col gap-6" data-reveal-root>
    <GlassCard :level="1" class="p-5" data-reveal>
      <div class="flex flex-wrap items-end gap-4">
        <div>
          <label class="field-label" for="outcome-date">归属日</label>
          <input id="outcome-date" v-model="date" type="date" class="field-input w-44" />
        </div>
        <div>
          <span class="field-label">范围</span>
          <Segmented v-model="scope" :options="scopeOptions" />
        </div>
        <p class="m-0 ml-auto text-xs text-[var(--text-muted)]">
          与首屏成果卡同口径：<code>work_date</code> = 所选日，只看显式标记（D-3）
        </p>
      </div>
    </GlassCard>

    <div v-if="isCockpit" class="page-hud">
      <SigScope :items="scopeItems" label="OUTCOME·SCOPE" />
      <HudSysbar :segments="sysSegments" @select="onSysSelect" />
    </div>

    <GlassCard :level="2" class="p-6" data-reveal>
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">工作成果 · 手工打标</h3>
        <span class="zone-meta">已打标 {{ flaggedCount }} / {{ rows.length }} 条</span>
      </header>

      <p v-if="truncated" class="m-0 mb-3 text-xs text-[var(--warning)]">
        当日共 {{ total }} 条，仅展示前 {{ rows.length }} 条（计数以首屏成果卡为准）
      </p>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="64px" />
        <Skeleton height="64px" />
        <Skeleton height="64px" />
      </div>
      <div v-else-if="!visibleRows.length" class="empty-state">
        <p class="m-0">
          {{ scope === 'all' ? '这一天还没有任务' : scope === 'flagged' ? '还没有已打标的成果' : '没有未打标的任务' }}
        </p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="visibleRows.length" key="list" class="flex flex-col gap-2">
          <div
            v-for="(row, i) in visibleRows"
            :key="row.id"
            class="outcome-row stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <div class="outcome-main">
              <span
                :class="['status-badge', `tone-${(TASK_STATUS_META[row.status as keyof typeof TASK_STATUS_META] ?? TASK_STATUS_META.todo).tone}`]"
              >
                {{ (TASK_STATUS_META[row.status as keyof typeof TASK_STATUS_META] ?? TASK_STATUS_META.todo).label }}
              </span>
              <span class="outcome-title">{{ row.title }}</span>
              <span v-if="row.project" class="chip due-chip">{{ row.project }}</span>
              <span v-if="pendingIds.includes(row.id)" class="chip due-chip">待同步</span>
            </div>
            <div class="outcome-kinds">
              <button
                v-for="k in OUTCOME_KIND_LIST"
                :key="k"
                type="button"
                :class="['kind-btn', { on: isOn(row, k) }]"
                :disabled="savingId !== null || pendingIds.includes(row.id)"
                :aria-pressed="isOn(row, k)"
                :title="`${isOn(row, k) ? '取消' : '标记'}「${OUTCOME_LABELS[k]}」`"
                @click="toggle(row, k)"
              >
                {{ OUTCOME_LABELS[k] }}
              </button>
            </div>
          </div>
        </div>
      </Transition>
    </GlassCard>
  </div>
</template>