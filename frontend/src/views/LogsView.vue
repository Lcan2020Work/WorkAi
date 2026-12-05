<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import KanbanBoard from '@/components/business/KanbanBoard.vue'
import LogCard from '@/components/business/LogCard.vue'
import LogForm from '@/components/business/LogForm.vue'
import TimelineList from '@/components/business/TimelineList.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import Segmented from '@/components/ui/Segmented.vue'
import SigScope from '@/components/ui/SigScope.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import {
  deleteTask,
  updateTask,
  startTimer,
  stopTimer,
  addSubtask,
  updateSubtask,
  removeSubtask,
} from '@/api/tasks'
import { usePageKeys } from '@/composables/useCockpitKeys'
import { useReveal } from '@/composables/useReveal'
import { useViewMode } from '@/composables/useViewMode'
import { isQueuedError } from '@/api/client'
import { useEntityCacheStore, isLocalRow } from '@/stores/entityCache'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { HudSegment, ScopeItem } from '@/types/hud'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import { LOG_TYPES } from '@/types/log'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { LOG_TYPE_META } from '@/utils/logMeta'
import { fadeEnter, fadeLeave, modalEnter, modalLeave } from '@/utils/motion'
import { patchFromLogPayload, taskToLogEntry } from '@/utils/taskAdapter'

const toast = useToastStore()
const { mode: viewMode } = useViewMode()
const isCockpit = computed(() => viewMode.value === 'cockpit')
const offline = useOfflineStore()
const cache = useEntityCacheStore()

const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)

type TypeFilter = LogType | 'all'
type ViewMode = 'list' | 'board' | 'timeline'

const mode = ref<ViewMode>('list')
const modeOptions: { value: ViewMode; label: string }[] = [
  { value: 'list', label: '列表' },
  { value: 'board', label: '看板' },
  { value: 'timeline', label: '时间轴' },
]

const filters = ref<{ date: string; type: TypeFilter; project: string; tag: string }>({
  date: '',
  type: 'all',
  project: '',
  tag: '',
})
/**
 * B3/D-8 + B6/TD-13：读源改 entityCache（全量基线 + 乐观写入）。
 * 过滤语义与服务端 /tasks 对齐：date / status / excludeStatus，服务端行和 loc 行一起返回。
 * 原 `listTasks` 单页 200 限制不再适用（缓存是全量），`truncated` 恒为 false。
 */
const tasks = computed(() => {
  const f = filters.value
  return cache.query({
    date: f.date || undefined,
    status: f.type === 'all' ? undefined : f.type,
    excludeStatus: f.type === 'all' ? ['archived'] : undefined,
  })
})
const serverTotal = computed(() => tasks.value.length)
const loading = computed(() => !cache.hydrated)

/** 项目/标签筛选客户端过滤：/tasks 无项目名模糊/标签参数（q 是标题关键字），不发明参数。 */
const logs = computed<LogEntry[]>(() => {
  const proj = filters.value.project.trim().toLowerCase()
  const tag = filters.value.tag.trim().toLowerCase()
  return tasks.value
    .map(taskToLogEntry)
    .filter(
      (l) =>
        (!proj || l.project.toLowerCase().includes(proj)) &&
        (!tag || l.tags.some((t) => t.toLowerCase().includes(tag))),
    )
})
/** 单页无分页截断（全量缓存在 IDB 里），诚实展示。 */
const truncated = computed(() => false)

const typeOptions: { value: TypeFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  ...LOG_TYPES.map((t) => ({ value: t, label: LOG_TYPE_META[t].label })),
]

async function load() {
  // B6：load 触发增量同步，entityCache 自动反映服务端变化
  await offline.refreshState()
}

onMounted(load)
// B6：过滤条件改由 computed 自动响应，无需 watch filters
watch(
  filters,
  () => {
    /* cache 计算属性自动重算，无需额外 fetch */
  },
  { deep: true },
)

/* 八轮：仪表语言延伸——示波镜 blip 点击=状态过滤，灯条=链路/过滤操控 */
const SCOPE_TONES: Record<LogType, ScopeItem['tone']> = {
  done: 'success',
  doing: 'primary',
  todo: 'warning',
  blocked: 'danger',
  note: 'neutral',
}
const scopeItems = computed<ScopeItem[]>(() =>
  LOG_TYPES.map((t) => ({
    key: t,
    label: LOG_TYPE_META[t].label,
    tone: SCOPE_TONES[t],
    count: logs.value.filter((l) => l.type === t).length,
  })),
)

function onScopeSelect(key: string) {
  filters.value.type = key as LogType
}

const linkOk = computed(() => offline.online && offline.backendUp !== false)
const filterCount = computed(
  () =>
    (filters.value.date ? 1 : 0) +
    (filters.value.type !== 'all' ? 1 : 0) +
    (filters.value.project ? 1 : 0) +
    (filters.value.tag ? 1 : 0),
)
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  { key: 'rec', label: `REC·${logs.value.length}`, title: '当前筛选命中条数' },
  {
    key: 'flt',
    label: `FLT·${filterCount.value}`,
    tone: filterCount.value ? 'warn' : undefined,
    action: true,
    title: '点击清空全部筛选',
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
  if (key === 'link') {
    void offline.flush(true).then(() => offline.refreshState())
  } else if (key === 'flt') {
    filters.value = { date: '', type: 'all', project: '', tag: '' }
  } else if (key === 'outbox') {
    window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
  }
}

/* 十轮：页级键盘操控（cockpit）：1/2/3 三视图、X 清筛选 */
usePageKeys({
  '1': () => {
    mode.value = 'list'
  },
  '2': () => {
    mode.value = 'board'
  },
  '3': () => {
    mode.value = 'timeline'
  },
  x: () => {
    filters.value = { date: '', type: 'all', project: '', tag: '' }
  },
})

const editing = ref<LogEntry | null>(null)
const saving = ref(false)

/** 写操作从原始 Task 行取 base_version；找不到（列表已变）则重拉。 */
function rawTask(id: number) {
  return tasks.value.find((t) => t.id === id)
}

function isConflict(err: unknown): boolean {
  return (err as { response?: { status?: number } })?.response?.status === 409
}

async function onSave(payload: LogCreatePayload) {
  const t = editing.value ? rawTask(editing.value.id) : undefined
  if (!t) return
  saving.value = true
  try {
    const patch = patchFromLogPayload(payload)
    if (isLocalRow(t)) {
      // B6 / TD-13：离线新建行未进服务端，直接改本地缓存 + 更新队列里的 create op payload
      await cache.updateLocal(t.key, patch)
      await offline.mergeIntoCreateOp(t.ref_uuid!, patch)
    } else {
      const updated = await updateTask(
        t.id,
        { ...patch, base_version: t.version },
        crypto.randomUUID(),
      )
      await cache.applyTask(updated)
    }
    toast.push('记录已更新')
    editing.value = null
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已提示并入队，applyOp 已乐观更新缓存
      editing.value = null
    } else if (isConflict(err)) {
      toast.pushError(err, '版本冲突，已同步最新状态')
      editing.value = null
      await offline.refreshState()
    } else {
      toast.pushError(err, '更新失败')
    }
  } finally {
    saving.value = false
  }
}

async function onRemove(id: number) {
  if (!window.confirm('确定删除这条记录吗？')) return
  const t = rawTask(id)
  if (!t) return
  try {
    if (isLocalRow(t)) {
      // B6：本地行服务端不存在，干掉队列里的 create 及 dependent，从缓存移除
      await offline.dropPendingCreate(t.ref_uuid!)
      await cache.dropRow(t.key)
    } else {
      await deleteTask(id, crypto.randomUUID())
      await cache.markDeleted(id)
    }
    toast.push('记录已删除', 'info')
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除失败')
  }
}

async function onMove(id: number, type: LogType) {
  const t = rawTask(id)
  if (!t) return
  try {
    if (isLocalRow(t)) {
      // B6：本地行流转到缓存 + 更新 create op payload
      await cache.updateLocal(t.key, { status: type })
      await offline.mergeIntoCreateOp(t.ref_uuid!, { status: type })
    } else {
      const updated = await updateTask(
        id,
        { status: type, base_version: t.version },
        crypto.randomUUID(),
      )
      await cache.applyTask(updated)
    }
    toast.push(`已流转至「${LOG_TYPE_META[type].label}」`, 'info')
  } catch (err) {
    if (isQueuedError(err)) {
      // applyOp 已乐观更新缓存
    } else if (isConflict(err)) {
      toast.pushError(err, '版本冲突，已同步最新状态')
      await offline.refreshState()
    } else {
      toast.pushError(err, '流转失败')
    }
  }
}

/* 计时/子任务入口已恢复（B5 / §四.11）：全部走 /tasks，不收 base_version（后写者胜，
 * 无 409 路径）；写后 syncAfterWrite 补快照 + feed。离线时拦截器入队（sync 五新 op，
 * D-9），toast.pushError 对已入队错误自动跳过。 */
async function onTimer(log: LogEntry) {
  const t = rawTask(log.id)
  if (!t) return
  const running = !!log.start_time && !log.end_time
  try {
    if (isLocalRow(t)) {
      // B6：本地行计时走入队（blocked 直到 create settle），缓存 applyOp 由 enqueueOp 触发
      await offline.enqueueOp({
        entity: 'task',
        op: running ? 'timer_stop' : 'timer_start',
        entity_id: null,
        ref_uuid: t.ref_uuid,
        base_version: null,
        minutes: null,
        kind: null,
        payload: { at: new Date().toISOString().slice(0, 19) },
        summary: `${running ? '停止计时' : '开始计时'}「${t.title.slice(0, 20)}」`,
      })
    } else {
      const result = running
        ? await stopTimer(log.id, crypto.randomUUID())
        : await startTimer(log.id, crypto.randomUUID())
      await cache.applyTask(result)
    }
    toast.push(running ? '计时已停止，时长已计入' : '计时已开始')
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, running ? '停止计时失败' : '开始计时失败')
  }
}

async function onSubtaskAdd(logId: number, title: string) {
  const t = rawTask(logId)
  if (!t) return
  if (isLocalRow(t)) {
    // B6 / §四.12 约束：本地行没有服务端 id，子任务无法乐观插入，提示用户先同步
    toast.push('子任务需联网后添加，请先同步行', 'warning')
    return
  }
  try {
    const updated = await addSubtask(logId, title, crypto.randomUUID())
    await cache.applyTask(updated)
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '添加子任务失败')
  }
}

async function onSubtaskToggle(logId: number, subtaskId: number, done: boolean) {
  const t = rawTask(logId)
  if (t && isLocalRow(t)) {
    toast.push('子任务需联网后操作，请先同步行', 'warning')
    return
  }
  try {
    const updated = await updateSubtask(logId, subtaskId, { done }, crypto.randomUUID())
    await cache.applyTask(updated)
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '子任务状态更新失败')
  }
}

async function onSubtaskRemove(logId: number, subtaskId: number) {
  const t = rawTask(logId)
  if (t && isLocalRow(t)) {
    toast.push('子任务需联网后操作，请先同步行', 'warning')
    return
  }
  try {
    const updated = await removeSubtask(logId, subtaskId, crypto.randomUUID())
    await cache.applyTask(updated)
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除子任务失败')
  }
}
</script>

<template>
  <div ref="pageEl" class="flex flex-col gap-6" data-reveal-root>
    <GlassCard :level="1" class="p-5" data-reveal>
      <div class="flex flex-wrap items-end gap-4">
        <div>
          <span class="field-label">视图</span>
          <Segmented v-model="mode" :options="modeOptions" />
        </div>
        <div>
          <label class="field-label" for="filter-date">日期</label>
          <input id="filter-date" v-model="filters.date" type="date" class="field-input w-44" />
        </div>
        <div v-if="mode !== 'board'">
          <span class="field-label">状态</span>
          <Segmented v-model="filters.type" :options="typeOptions" />
        </div>
        <div class="min-w-36 flex-1">
          <label class="field-label" for="filter-project">项目关键词</label>
          <input
            id="filter-project"
            v-model="filters.project"
            class="field-input"
            placeholder="按项目名模糊搜索"
          />
        </div>
        <div class="min-w-32">
          <label class="field-label" for="filter-tag">标签</label>
          <input id="filter-tag" v-model="filters.tag" class="field-input" placeholder="tag" />
        </div>
      </div>
    </GlassCard>

    <div v-if="isCockpit" class="page-hud">
      <SigScope :items="scopeItems" label="REC·SCOPE" @select="onScopeSelect" />
      <HudSysbar :segments="sysSegments" @select="onSysSelect" />
    </div>

    <GlassCard :level="2" class="p-6" data-reveal>
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">
          {{ mode === 'list' ? '全部记录' : mode === 'board' ? '状态看板 · 拖拽流转' : '时间轴' }}
        </h3>
        <span class="zone-meta">
          {{ logs.length }} 条<template v-if="truncated">
            · 仅载前 200 / 共 {{ serverTotal }}</template
          >
        </span>
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="64px" />
        <Skeleton height="64px" />
        <Skeleton height="64px" />
      </div>
      <div v-else-if="!logs.length" class="empty-state">
        <p class="m-0">没有符合条件的记录</p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <KanbanBoard
          v-if="mode === 'board'"
          key="board"
          :logs="logs"
          @move="onMove"
          @edit="editing = $event"
        />
        <TimelineList v-else-if="mode === 'timeline'" key="timeline" :logs="logs" />
        <div v-else key="list" class="flex flex-col gap-2">
          <LogCard
            v-for="(log, i) in logs"
            :key="log.id"
            :log="log"
            show-actions
            class="stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
            @edit="editing = $event"
            @remove="onRemove"
            @timer="onTimer"
            @subtask-add="onSubtaskAdd"
            @subtask-toggle="onSubtaskToggle"
            @subtask-remove="onSubtaskRemove"
          />
        </div>
      </Transition>
    </GlassCard>

    <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
      <div v-if="editing" class="modal-mask" @click.self="editing = null">
        <GlassCard :level="3" class="w-full max-w-lg p-6">
          <div class="mb-4 flex items-center justify-between">
            <h3 class="m-0 text-base font-semibold">编辑记录</h3>
            <button class="btn-glow btn-ghost btn-sm" type="button" @click="editing = null">
              关闭
            </button>
          </div>
          <LogForm :initial="editing" :loading="saving" submit-label="保存修改" @submit="onSave" />
        </GlassCard>
      </div>
    </Transition>
  </div>
</template>
