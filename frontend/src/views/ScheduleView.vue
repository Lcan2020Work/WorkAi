<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { isQueuedError } from '@/api/client'
import {
  createEvent,
  createRecurrence,
  deleteEvent,
  deleteRecurrence,
  getRecurrence,
  listEvents,
  updateEvent,
  updateRecurrence,
} from '@/api/info'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useInfoCacheStore } from '@/stores/infoCache'
import { useOfflineStore } from '@/stores/offline'
import { useOverviewStore } from '@/stores/overview'
import { useToastStore } from '@/stores/toast'
import {
  EVENT_STATUS_LABELS,
  RECURRENCE_FREQ_LABELS,
  WEEKDAY_LABELS,
  type Event,
  type EventStatus,
  type RecurrenceFreq,
} from '@/types/info'
import {
  localInputToUtcNaive,
  prettyDate,
  prettyTime,
  todayStr,
  utcNaiveToLocalInput,
} from '@/utils/date'
import { fadeEnter, fadeLeave, modalEnter, modalLeave } from '@/utils/motion'

/**
 * 日程安排页（M2-B，信息管理 §七 `/schedule`）。
 *
 * 三条纪律：
 * 1. **日期参数是本地日历日**（`date=YYYY-MM-DD`），事件时刻字段是 naive UTC
 *    （ADR-011）——表单用 `<input type="datetime-local">`（本地时刻），提交前过
 *    `localInputToUtcNaive`，回显过 `utcNaiveToLocalInput`，两边都不许直接拼字符串。
 * 2. **基准日取首屏快照**（`ov.snapDate`）：首屏 schedule 卡就是按这个日历日聚合的，
 *    进页面默认显示同一天，两个界面的「今天」必须是同一个今天（工作中心 §五.4）。
 * 3. **事件不跨表派生**：`task_id` 只是可空外键字段，M2 不做任务↔日程互转
 *    （nav.ts planned 里那条留给后续里程碑），界面上不放会必然失败的入口。
 *
 * M2-B 缓存：读源是 `infoCache.queryEvents(date)`（与服务端 `list_in_window` 同谓词：
 * `start_at < day_end AND (end_at IS NULL OR end_at > day_start)`）；load() 只负责
 * 「拉页入缓存」，离线时失败不弹错、不清屏。
 *
 * TD-37 重复日程：occurrence 就是普通事件行（行上「重复」徽标可打开系列弹窗）；
 * 新建时可选重复频率 → 走 `/recurrences`（即时物化未来 90 天）。该组接口进不了
 * 同步协议（D-19 同口径）——离线时重复入口与系列操作一律置灰，不做半吊子本地模拟。
 */
const toast = useToastStore()
const ov = useOverviewStore()
const offline = useOfflineStore()
const info = useInfoCacheStore()

const date = ref(ov.snapDate ?? todayStr())
const scope = ref<'all' | EventStatus>('all')
const scopeOptions: { value: 'all' | EventStatus; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'planned', label: '计划中' },
  { value: 'done', label: '已完成' },
  { value: 'canceled', label: '已取消' },
]

const rows = computed(() => {
  const list = info.queryEvents(date.value)
  return scope.value === 'all' ? list : list.filter((e) => e.status === scope.value)
})
/** 在线时用服务端 meta.total（权威）；离线/失败时回落为缓存行数。 */
const onlineTotal = ref<number | null>(null)
const total = computed(() => onlineTotal.value ?? rows.value.length)
const loading = ref(true)
const saving = ref(false)
const actionId = ref<number | null>(null)

const dayLabel = computed(() => prettyDate(date.value))
const isToday = computed(() => date.value === todayStr())

/** 时间轴顺序：全天事件在前，其余按 start_at 升序（同格式 naive UTC 串，字典序即时间序）。 */
const sorted = computed(() =>
  [...rows.value].sort((a, b) => {
    if (a.all_day !== b.all_day) return a.all_day ? -1 : 1
    return a.start_at < b.start_at ? -1 : a.start_at > b.start_at ? 1 : 0
  }),
)

async function load() {
  loading.value = true
  await info.hydrate()
  try {
    const page = await listEvents({
      date: date.value,
      status: scope.value === 'all' ? undefined : scope.value,
      limit: 200,
    })
    await info.mirror('event', page.items)
    onlineTotal.value = page.total
  } catch (err) {
    // 离线/后端掉线：不弹错、不清屏——读数回落为缓存行数
    if (offline.online && offline.backendUp !== false) toast.pushError(err, '日程加载失败')
    onlineTotal.value = null
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load()
  void ov.refresh()
})

watch(date, () => {
  void load()
})

function onScopeChange() {
  void load()
}

function shiftDay(delta: number) {
  const d = new Date(`${date.value}T00:00:00`)
  if (Number.isNaN(d.getTime())) return
  d.setDate(d.getDate() + delta)
  const p = (n: number) => String(n).padStart(2, '0')
  date.value = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

// ── 新建 / 编辑弹窗 ─────────────────────────────────────────────────────
interface Draft {
  id: number | null
  title: string
  /** datetime-local 值（本地时刻）；全天事件只用日期部分。 */
  startLocal: string
  endLocal: string
  allDay: boolean
  location: string
  note: string
  status: EventStatus
  baseVersion: number
  /** TD-37：所属系列（编辑时提示「只改这一次」并提供系列入口）。 */
  recurrenceId: number | null
}

const editing = ref<Draft | null>(null)

/** recurrences 不进同步协议（D-19）：任一侧不可达时系列操作整体置灰。 */
const canWriteSeries = computed(() => offline.online && offline.backendUp !== false)

// ── 新建弹窗的重复选择器（仅新建时出现）───────────────────────────────
const repeatFreq = ref<'' | RecurrenceFreq>('')
const repeatInterval = ref(1)
const repeatWeekdays = ref<number[]>([])
const repeatUntil = ref('')

function toggleWeekday(day: number) {
  const idx = repeatWeekdays.value.indexOf(day)
  if (idx >= 0) repeatWeekdays.value.splice(idx, 1)
  else repeatWeekdays.value.push(day)
}

function sortedWeekdays(days: number[]): string | null {
  return days.length ? [...days].sort((a, b) => a - b).join(',') : null
}

const draftValid = computed(() => {
  const d = editing.value
  return Boolean(d && d.title.trim() && d.startLocal)
})

function openCreate() {
  editing.value = {
    id: null,
    title: '',
    startLocal: `${date.value}T09:00`,
    endLocal: '',
    allDay: false,
    location: '',
    note: '',
    status: 'planned',
    baseVersion: 0,
    recurrenceId: null,
  }
  repeatFreq.value = ''
  repeatInterval.value = 1
  repeatWeekdays.value = []
  repeatUntil.value = ''
}

function openEdit(row: Event) {
  editing.value = {
    id: row.id,
    title: row.title,
    startLocal: utcNaiveToLocalInput(row.start_at),
    endLocal: utcNaiveToLocalInput(row.end_at),
    allDay: row.all_day,
    location: row.location ?? '',
    note: row.note ?? '',
    status: row.status,
    baseVersion: row.version,
    recurrenceId: row.recurrence_id,
  }
}

async function save() {
  const d = editing.value
  if (!d || !draftValid.value || saving.value) return
  if (!d.allDay && d.endLocal && d.endLocal < d.startLocal) {
    toast.push('结束时间早于开始时间', 'warning')
    return
  }
  // 全天事件：日期部分 + 本地零点 → UTC；非全天：datetime-local 原样转 UTC
  const start_at = d.allDay
    ? localInputToUtcNaive(`${d.startLocal.slice(0, 10)}T00:00`)
    : localInputToUtcNaive(d.startLocal)
  const end_at = d.allDay ? null : d.endLocal ? localInputToUtcNaive(d.endLocal) : null

  saving.value = true
  try {
    if (d.id === null && repeatFreq.value) {
      // 重复日程走 /recurrences（D-19：不进离线队列，离线入口已置灰，这里再兜一道）
      if (!canWriteSeries.value) {
        toast.push('离线状态不能创建重复日程', 'warning')
        return
      }
      await createRecurrence(
        {
          title: d.title.trim(),
          freq: repeatFreq.value,
          interval: repeatInterval.value,
          byweekday: repeatFreq.value === 'weekly' ? sortedWeekdays(repeatWeekdays.value) : null,
          month_day: repeatFreq.value === 'monthly' ? Number(d.startLocal.slice(8, 10)) : null,
          start_at,
          end_at,
          all_day: d.allDay,
          location: d.location.trim() || null,
          note: d.note.trim() || null,
          until_date: repeatUntil.value || null,
        },
        `recurrence-create-${Date.now()}`,
      )
      toast.push('重复日程已创建（已生成未来 90 天安排）', 'info')
    } else if (d.id === null) {
      await createEvent({
        title: d.title.trim(),
        start_at,
        end_at,
        all_day: d.allDay,
        location: d.location.trim() || null,
        note: d.note.trim() || null,
        status: d.status,
      }, `event-create-${Date.now()}`)
      toast.push('日程已创建', 'info')
    } else {
      await updateEvent(
        d.id,
        {
          title: d.title.trim(),
          start_at,
          end_at,
          all_day: d.allDay,
          location: d.location.trim() || null,
          note: d.note.trim() || null,
          status: d.status,
          base_version: d.baseVersion,
        },
        `event-update-${d.id}-${Date.now()}`,
      )
      toast.push('日程已更新', 'info')
    }
    editing.value = null
    await load()
    void ov.refresh()
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已入队：关掉弹窗等联网补传（opFromRequest 的 /events 分支见 stores/offline）
      editing.value = null
      await load()
    } else {
      toast.pushError(err, d.id === null ? '创建失败' : '更新失败')
    }
  } finally {
    saving.value = false
  }
}

async function setStatus(row: Event, status: EventStatus) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await updateEvent(
      row.id,
      { status, base_version: row.version },
      `event-status-${row.id}-${status}-${Date.now()}`,
    )
    await load()
    void ov.refresh()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '状态更新失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

async function remove(row: Event) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await deleteEvent(row.id, `event-del-${row.id}-${Date.now()}`)
    toast.push('已删除', 'info')
    await load()
    void ov.refresh()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

// ── 系列弹窗（TD-37：改系列 / 删系列；离线整体置灰）─────────────────────
interface SeriesDraft {
  id: number
  title: string
  freq: RecurrenceFreq
  interval: number
  weekdays: number[]
  monthDay: number | '' | null
  startLocal: string
  endLocal: string
  allDay: boolean
  location: string
  note: string
  untilDate: string
  baseVersion: number
}

const series = ref<SeriesDraft | null>(null)
const seriesLoading = ref(false)
const seriesSaving = ref(false)
const seriesDeleting = ref(false)
const deleteMode = ref<'future' | 'all'>('future')

function toggleSeriesWeekday(day: number) {
  const s = series.value
  if (!s) return
  const idx = s.weekdays.indexOf(day)
  if (idx >= 0) s.weekdays.splice(idx, 1)
  else s.weekdays.push(day)
}

async function openSeries(recurrenceId: number) {
  seriesLoading.value = true
  try {
    const rec = await getRecurrence(recurrenceId)
    if (!rec) {
      toast.push('该重复规则的源数据已不存在（可能被删除）', 'warning')
      return
    }
    series.value = {
      id: rec.id,
      title: rec.title,
      freq: rec.freq,
      interval: rec.interval,
      weekdays: rec.byweekday
        ? rec.byweekday
            .split(',')
            .map((s) => Number(s))
            .filter((n) => !Number.isNaN(n))
        : [],
      monthDay: rec.month_day,
      startLocal: utcNaiveToLocalInput(rec.start_at),
      endLocal: utcNaiveToLocalInput(rec.end_at),
      allDay: rec.all_day,
      location: rec.location ?? '',
      note: rec.note ?? '',
      untilDate: rec.until_date ?? '',
      baseVersion: rec.version,
    }
    deleteMode.value = 'future'
  } catch (err) {
    toast.pushError(err, '重复规则加载失败')
  } finally {
    seriesLoading.value = false
  }
}

function openSeriesFromEdit() {
  const rid = editing.value?.recurrenceId
  editing.value = null
  if (rid) void openSeries(rid)
}

async function saveSeries() {
  const s = series.value
  if (!s || seriesSaving.value) return
  if (!canWriteSeries.value) {
    toast.push('离线状态不能修改重复规则', 'warning')
    return
  }
  if (!s.title.trim() || !s.startLocal) return
  if (!s.allDay && s.endLocal && s.endLocal < s.startLocal) {
    toast.push('结束时间早于开始时间', 'warning')
    return
  }
  const start_at = s.allDay
    ? localInputToUtcNaive(`${s.startLocal.slice(0, 10)}T00:00`)
    : localInputToUtcNaive(s.startLocal)
  const end_at = s.allDay ? null : s.endLocal ? localInputToUtcNaive(s.endLocal) : null
  seriesSaving.value = true
  try {
    await updateRecurrence(
      s.id,
      {
        title: s.title.trim(),
        freq: s.freq,
        interval: s.interval,
        byweekday: s.freq === 'weekly' ? sortedWeekdays(s.weekdays) : null,
        month_day: s.freq === 'monthly' && s.monthDay !== '' ? s.monthDay : null,
        start_at,
        end_at,
        all_day: s.allDay,
        location: s.location.trim() || null,
        note: s.note.trim() || null,
        until_date: s.untilDate || null,
        base_version: s.baseVersion,
      },
      `recurrence-update-${s.id}-${Date.now()}`,
    )
    toast.push('系列已更新：未来安排已按新规则重建（单条例外已重置）', 'info')
    series.value = null
    await load()
    void ov.refresh()
  } catch (err) {
    toast.pushError(err, '系列更新失败')
  } finally {
    seriesSaving.value = false
  }
}

async function removeSeries() {
  const s = series.value
  if (!s || seriesDeleting.value) return
  if (!canWriteSeries.value) {
    toast.push('离线状态不能删除重复规则', 'warning')
    return
  }
  const hint =
    deleteMode.value === 'all'
      ? `删除系列「${s.title}」及全部历史安排？此操作不可恢复。`
      : `取消系列「${s.title}」今天起的未完成安排？（历史保留）`
  if (!window.confirm(hint)) return
  seriesDeleting.value = true
  try {
    await deleteRecurrence(s.id, deleteMode.value, `recurrence-del-${s.id}-${Date.now()}`)
    toast.push(deleteMode.value === 'all' ? '系列及历史安排已删除' : '已取消系列的未来安排', 'info')
    series.value = null
    await load()
    void ov.refresh()
  } catch (err) {
    toast.pushError(err, '系列删除失败')
  } finally {
    seriesDeleting.value = false
  }
}

function statusTone(status: EventStatus): string {
  return status === 'done' ? 'success' : status === 'planned' ? 'warning' : 'neutral'
}

/** 时间列文案：全天 / HH:mm–HH:mm（end 缺省只显示开始）。 */
function timeLabel(row: Event): string {
  if (row.all_day) return '全天'
  const start = prettyTime(row.start_at)
  return row.end_at ? `${start}–${prettyTime(row.end_at)}` : start
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <button class="kind-btn" type="button" @click="shiftDay(-1)">‹ 前一天</button>
        <input v-model="date" class="field-input" type="date" aria-label="选择日期" />
        <button class="kind-btn" type="button" @click="shiftDay(1)">后一天 ›</button>
        <button class="kind-btn" type="button" :disabled="isToday" @click="date = todayStr()">
          今天
        </button>
        <span class="text-sm font-medium">{{ dayLabel }}</span>
        <span class="text-xs text-[var(--text-muted)]">共 {{ total }} 个日程</span>
        <Segmented
          v-model="scope"
          :options="scopeOptions"
          class="ml-auto"
          @update:model-value="onScopeChange"
        />
        <button class="btn-glow btn-primary btn-sm" type="button" @click="openCreate">
          新建日程
        </button>
      </div>
      <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
        与首屏「今日日程」卡同口径：按本地日历日查询（跨天事件在相邻两天都出现）；提交时刻按 UTC 存储（ADR-011）
      </p>
    </GlassCard>

    <GlassCard :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">时间轴</h3>
        <span class="zone-meta">{{ dayLabel }}</span>
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="48px" />
        <Skeleton height="48px" />
        <Skeleton height="48px" />
      </div>
      <div v-else-if="!sorted.length" class="empty-state">
        <p class="m-0">
          {{ scope === 'all' ? '这一天还没有安排——新建第一个日程' : '这一档没有日程' }}
        </p>
        <button
          v-if="scope === 'all'"
          class="btn-glow btn-primary btn-sm"
          type="button"
          @click="openCreate"
        >
          新建日程
        </button>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="sorted.length" key="list" class="flex flex-col gap-2">
          <div
            v-for="(row, i) in sorted"
            :key="row.id"
            class="outcome-row stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <div class="outcome-main">
              <span class="w-28 shrink-0 text-xs tabular-nums text-[var(--text-muted)]">
                {{ timeLabel(row) }}
              </span>
              <span :class="['status-badge', `tone-${statusTone(row.status)}`]">
                {{ EVENT_STATUS_LABELS[row.status] }}
              </span>
              <span class="outcome-title" :title="row.title">{{ row.title }}</span>
              <button
                v-if="row.recurrence_id"
                class="chip underline-offset-2 hover:underline"
                type="button"
                title="属于重复系列，点击查看 / 修改整个系列"
                @click="openSeries(row.recurrence_id)"
              >
                重复
              </button>
              <span v-if="row.location" class="chip">{{ row.location }}</span>
              <span v-if="info.isPending(row)" class="chip due-chip" title="在离线队列中，联网后自动补传">待同步</span>
              <span
                v-if="row.note"
                class="max-w-64 truncate text-xs text-[var(--text-muted)]"
                :title="row.note"
              >{{ row.note }}</span>
            </div>
            <div class="flex shrink-0 gap-2">
              <button
                v-if="row.status === 'planned'"
                class="kind-btn on"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'done')"
              >
                完成
              </button>
              <button
                v-if="row.status === 'planned'"
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'canceled')"
              >
                取消
              </button>
              <button
                v-if="row.status === 'canceled'"
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'planned')"
              >
                恢复
              </button>
              <button
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="openEdit(row)"
              >
                编辑
              </button>
              <button
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="remove(row)"
              >
                删除
              </button>
            </div>
          </div>
        </div>
      </Transition>
    </GlassCard>

    <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
      <div v-if="editing" class="modal-mask" @click.self="editing = null">
        <GlassCard :level="3" class="w-full max-w-lg p-6">
          <div class="mb-4 flex items-center justify-between">
            <h3 class="m-0 text-base font-semibold">
              {{ editing.id === null ? '新建日程' : '编辑日程' }}
            </h3>
            <button class="btn-glow btn-ghost btn-sm" type="button" @click="editing = null">
              关闭
            </button>
          </div>

          <form class="flex flex-col gap-3" @submit.prevent="save">
            <p
              v-if="editing.recurrenceId"
              class="m-0 rounded-lg border border-[var(--line-soft)] px-3 py-2 text-xs text-[var(--text-muted)]"
            >
              这是重复日程中的一次：保存只改这一次，删除只取消这一次。
              <button class="kind-btn ml-2" type="button" @click="openSeriesFromEdit">
                管理整个系列
              </button>
            </p>
            <div>
              <label class="field-label" for="event-title">标题</label>
              <input
                id="event-title"
                v-model="editing.title"
                class="field-input w-full"
                maxlength="200"
                placeholder="这件事是什么"
              />
            </div>
            <div class="flex flex-wrap items-end gap-3">
              <div>
                <label class="field-label" for="event-start">
                  {{ editing.allDay ? '日期' : '开始' }}
                </label>
                <input
                  id="event-start"
                  v-model="editing.startLocal"
                  class="field-input"
                  :type="editing.allDay ? 'date' : 'datetime-local'"
                />
              </div>
              <div v-if="!editing.allDay">
                <label class="field-label" for="event-end">结束（可选）</label>
                <input
                  id="event-end"
                  v-model="editing.endLocal"
                  class="field-input"
                  type="datetime-local"
                />
              </div>
              <label class="flex items-center gap-2 pb-2 text-sm">
                <input v-model="editing.allDay" type="checkbox" />
                全天
              </label>
            </div>
            <div v-if="editing.id === null" class="flex flex-wrap items-end gap-3">
              <div>
                <label class="field-label" for="event-repeat">重复</label>
                <select
                  id="event-repeat"
                  v-model="repeatFreq"
                  class="field-input"
                  :disabled="!canWriteSeries"
                >
                  <option value="">不重复</option>
                  <option v-for="freq in (['daily', 'weekly', 'monthly'] as const)" :key="freq" :value="freq">
                    {{ RECURRENCE_FREQ_LABELS[freq] }}
                  </option>
                </select>
              </div>
              <div v-if="repeatFreq">
                <label class="field-label" for="event-repeat-interval">间隔</label>
                <input
                  id="event-repeat-interval"
                  v-model.number="repeatInterval"
                  class="field-input w-24"
                  type="number"
                  min="1"
                  max="99"
                />
              </div>
              <div v-if="repeatFreq === 'weekly'">
                <label class="field-label">星期</label>
                <div class="flex gap-1">
                  <button
                    v-for="(label, idx) in WEEKDAY_LABELS"
                    :key="idx"
                    type="button"
                    :class="['kind-btn', { on: repeatWeekdays.includes(idx) }]"
                    @click="toggleWeekday(idx)"
                  >
                    {{ label }}
                  </button>
                </div>
              </div>
              <div v-if="repeatFreq">
                <label class="field-label" for="event-repeat-until">终止日（可选）</label>
                <input id="event-repeat-until" v-model="repeatUntil" class="field-input" type="date" />
              </div>
            </div>
            <p
              v-if="editing.id === null && repeatFreq && !canWriteSeries"
              class="m-0 text-xs text-[var(--text-muted)]"
            >
              离线状态不能创建重复日程（规则不进离线队列，联网后再试）
            </p>
            <p
              v-else-if="editing.id === null && repeatFreq"
              class="m-0 text-xs text-[var(--text-muted)]"
            >
              重复规则会立即生成未来 90 天的安排；改系列时未来未完成项会按新规则重建
            </p>
            <div class="flex flex-wrap items-end gap-3">
              <div class="min-w-40 flex-1">
                <label class="field-label" for="event-location">地点（可选）</label>
                <input
                  id="event-location"
                  v-model="editing.location"
                  class="field-input w-full"
                  maxlength="200"
                  placeholder="会议室 / 线上"
                />
              </div>
              <div>
                <label class="field-label" for="event-status">状态</label>
                <select id="event-status" v-model="editing.status" class="field-input">
                  <option value="planned">计划中</option>
                  <option value="done">已完成</option>
                  <option value="canceled">已取消</option>
                </select>
              </div>
            </div>
            <div>
              <label class="field-label" for="event-note">备注（可选）</label>
              <textarea
                id="event-note"
                v-model="editing.note"
                class="field-input w-full"
                rows="3"
                placeholder="补充信息……"
              ></textarea>
            </div>
            <div class="flex items-center gap-2">
              <button
                class="btn-glow btn-primary btn-sm"
                type="submit"
                :disabled="!draftValid || saving"
              >
                {{ saving ? '保存中…' : '保存' }}
              </button>
              <span v-if="!draftValid" class="text-xs text-[var(--text-muted)]">
                标题与开始时间必填
              </span>
            </div>
          </form>
        </GlassCard>
      </div>
    </Transition>

    <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
      <div v-if="series" class="modal-mask" @click.self="series = null">
        <GlassCard :level="3" class="w-full max-w-lg p-6">
          <div class="mb-4 flex items-center justify-between">
            <h3 class="m-0 text-base font-semibold">重复系列</h3>
            <button class="btn-glow btn-ghost btn-sm" type="button" @click="series = null">
              关闭
            </button>
          </div>

          <form class="flex flex-col gap-3" @submit.prevent="saveSeries">
            <p
              class="m-0 rounded-lg border border-[var(--line-soft)] px-3 py-2 text-xs text-[var(--text-muted)]"
            >
              保存后按新规则重建今天起的未来安排（单条例外会被重置）；已完成的记录保留。
            </p>
            <p v-if="!canWriteSeries" class="m-0 text-xs text-[var(--text-muted)]">
              离线状态不能修改重复规则（本组接口不进离线队列，联网后再试）
            </p>
            <fieldset :disabled="!canWriteSeries" class="m-0 flex flex-col gap-3 border-0 p-0">
              <div>
                <label class="field-label" for="series-title">标题</label>
                <input
                  id="series-title"
                  v-model="series.title"
                  class="field-input w-full"
                  maxlength="200"
                />
              </div>
              <div class="flex flex-wrap items-end gap-3">
                <div>
                  <label class="field-label" for="series-start">
                    {{ series.allDay ? '日期' : '开始' }}
                  </label>
                  <input
                    id="series-start"
                    v-model="series.startLocal"
                    class="field-input"
                    :type="series.allDay ? 'date' : 'datetime-local'"
                  />
                </div>
                <div v-if="!series.allDay">
                  <label class="field-label" for="series-end">结束（可选）</label>
                  <input
                    id="series-end"
                    v-model="series.endLocal"
                    class="field-input"
                    type="datetime-local"
                  />
                </div>
                <label class="flex items-center gap-2 pb-2 text-sm">
                  <input v-model="series.allDay" type="checkbox" />
                  全天
                </label>
              </div>
              <div class="flex flex-wrap items-end gap-3">
                <div>
                  <label class="field-label" for="series-freq">频率</label>
                  <select id="series-freq" v-model="series.freq" class="field-input">
                    <option
                      v-for="freq in (['daily', 'weekly', 'monthly'] as const)"
                      :key="freq"
                      :value="freq"
                    >
                      {{ RECURRENCE_FREQ_LABELS[freq] }}
                    </option>
                  </select>
                </div>
                <div>
                  <label class="field-label" for="series-interval">间隔</label>
                  <input
                    id="series-interval"
                    v-model.number="series.interval"
                    class="field-input w-24"
                    type="number"
                    min="1"
                    max="99"
                  />
                </div>
                <div v-if="series.freq === 'weekly'">
                  <label class="field-label">星期</label>
                  <div class="flex gap-1">
                    <button
                      v-for="(label, idx) in WEEKDAY_LABELS"
                      :key="idx"
                      type="button"
                      :class="['kind-btn', { on: series.weekdays.includes(idx) }]"
                      @click="toggleSeriesWeekday(idx)"
                    >
                      {{ label }}
                    </button>
                  </div>
                </div>
                <div v-if="series.freq === 'monthly'">
                  <label class="field-label" for="series-month-day">每月几号</label>
                  <input
                    id="series-month-day"
                    v-model.number="series.monthDay"
                    class="field-input w-24"
                    type="number"
                    min="1"
                    max="31"
                  />
                </div>
                <div>
                  <label class="field-label" for="series-until">终止日（可选）</label>
                  <input
                    id="series-until"
                    v-model="series.untilDate"
                    class="field-input"
                    type="date"
                  />
                </div>
              </div>
              <div>
                <label class="field-label" for="series-location">地点（可选）</label>
                <input
                  id="series-location"
                  v-model="series.location"
                  class="field-input w-full"
                  maxlength="200"
                />
              </div>
              <div>
                <label class="field-label" for="series-note">备注（可选）</label>
                <textarea
                  id="series-note"
                  v-model="series.note"
                  class="field-input w-full"
                  rows="3"
                ></textarea>
              </div>
              <div class="flex items-center gap-2">
                <button class="btn-glow btn-primary btn-sm" type="submit" :disabled="seriesSaving">
                  {{ seriesSaving ? '保存中…' : '保存系列' }}
                </button>
              </div>
            </fieldset>
          </form>

          <div class="mt-4 flex flex-wrap items-end gap-3 border-t border-[var(--line-soft)] pt-4">
            <div>
              <label class="field-label" for="series-delete-mode">删除范围</label>
              <select
                id="series-delete-mode"
                v-model="deleteMode"
                class="field-input"
                :disabled="!canWriteSeries || seriesDeleting"
              >
                <option value="future">仅取消今天起的未完成安排（历史保留）</option>
                <option value="all">删除整个系列（含历史）</option>
              </select>
            </div>
            <button
              class="btn-glow btn-danger btn-sm"
              type="button"
              :disabled="!canWriteSeries || seriesDeleting"
              @click="removeSeries"
            >
              {{ seriesDeleting ? '删除中…' : '删除系列' }}
            </button>
          </div>
        </GlassCard>
      </div>
    </Transition>
  </div>
</template>