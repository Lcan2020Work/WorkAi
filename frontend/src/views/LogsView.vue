<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import KanbanBoard from '@/components/business/KanbanBoard.vue'
import LogCard from '@/components/business/LogCard.vue'
import LogForm from '@/components/business/LogForm.vue'
import TimelineList from '@/components/business/TimelineList.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { listLogs, deleteLog, updateLog } from '@/api/logs'
import { useLogs } from '@/composables/useLogs'
import { useReveal } from '@/composables/useReveal'
import { useToastStore } from '@/stores/toast'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import { LOG_TYPES } from '@/types/log'
import { LOG_TYPE_META } from '@/utils/logMeta'
import { fadeEnter, fadeLeave, modalEnter, modalLeave } from '@/utils/motion'

const toast = useToastStore()
const { startTimer, stopTimer } = useLogs()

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
const logs = ref<LogEntry[]>([])
const loading = ref(false)

const typeOptions: { value: TypeFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  ...LOG_TYPES.map((t) => ({ value: t, label: LOG_TYPE_META[t].label })),
]

async function load() {
  loading.value = true
  try {
    logs.value = await listLogs({
      date: filters.value.date || undefined,
      type: filters.value.type === 'all' ? undefined : filters.value.type,
      project: filters.value.project || undefined,
      tag: filters.value.tag || undefined,
      limit: 300,
    })
  } catch (err) {
    toast.push(err instanceof Error ? err.message : '加载失败', 'danger')
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(filters, load, { deep: true })

const editing = ref<LogEntry | null>(null)
const saving = ref(false)

async function onSave(payload: LogCreatePayload) {
  if (!editing.value) return
  saving.value = true
  try {
    await updateLog(editing.value.id, payload)
    toast.push('记录已更新')
    editing.value = null
    await load()
  } catch (err) {
    toast.pushError(err, '更新失败')
  } finally {
    saving.value = false
  }
}

async function onRemove(id: number) {
  if (!window.confirm('确定删除这条记录吗？')) return
  try {
    await deleteLog(id)
    toast.push('记录已删除', 'info')
    await load()
  } catch (err) {
    toast.pushError(err, '删除失败')
  }
}

async function onMove(id: number, type: LogType) {
  try {
    await updateLog(id, { type })
    toast.push(`已流转至「${LOG_TYPE_META[type].label}」`, 'info')
    await load()
  } catch (err) {
    toast.pushError(err, '流转失败')
  }
}

async function onTimer(log: LogEntry) {
  try {
    if (log.start_time && !log.end_time) {
      const stopped = await stopTimer(log.id)
      toast.push(`计时结束，本段专注 ${stopped.duration_min} 分钟`, 'info')
    } else {
      await startTimer(log.id)
      toast.push('计时开始', 'info')
    }
    await load()
  } catch (err) {
    toast.pushError(err, '计时操作失败')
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

    <GlassCard :level="2" class="p-6" data-reveal>
      <div class="mb-4 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">
          {{ mode === 'list' ? '全部记录' : mode === 'board' ? '状态看板 · 拖拽流转' : '时间轴' }}
        </h3>
        <span class="text-xs section-muted">{{ logs.length }} 条</span>
      </div>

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
