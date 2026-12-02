<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'

import BriefingCard from '@/components/business/BriefingCard.vue'
import FocusTimer from '@/components/business/FocusTimer.vue'
import LogCard from '@/components/business/LogCard.vue'
import LogForm from '@/components/business/LogForm.vue'
import TrendChart from '@/components/business/TrendChart.vue'
import TypeDonut from '@/components/business/TypeDonut.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import StatCard from '@/components/ui/StatCard.vue'
import { useCountUp } from '@/composables/useCountUp'
import { useLogs } from '@/composables/useLogs'
import { useReveal } from '@/composables/useReveal'
import { useToastStore } from '@/stores/toast'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import { fireConfetti } from '@/utils/fx'
import { formatDuration } from '@/utils/logMeta'
import { modalEnter, modalLeave } from '@/utils/motion'

const {
  todayLogs,
  stats,
  weekStats,
  loading,
  refresh,
  refreshWeek,
  create,
  update,
  remove,
  startTimer,
  stopTimer,
  addSubtask,
  toggleSubtask,
  removeSubtask,
} = useLogs()
const toast = useToastStore()
const saving = ref(false)

// 页面级 GSAP 入场编排：首屏 stagger，图表区进入视口再播放
const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)
const chartsEl = ref<HTMLElement | null>(null)
useReveal(chartsEl, { scroll: true })

const doneCount = useCountUp(computed(() => stats.value?.by_type.done ?? 0))
const doingCount = useCountUp(computed(() => stats.value?.by_type.doing ?? 0))
const todoCount = useCountUp(computed(() => stats.value?.by_type.todo ?? 0))
const blockedCount = useCountUp(computed(() => stats.value?.by_type.blocked ?? 0))

const focusLabel = computed(() => formatDuration(stats.value?.focus_min ?? 0) || '0m')
const weekDays = computed(() => weekStats.value?.days ?? [])
const weekByType = computed(
  () =>
    weekStats.value?.by_type ??
    ({
      done: 0,
      doing: 0,
      todo: 0,
      blocked: 0,
      note: 0,
    } as Record<LogType, number>),
)

onMounted(() => {
  void refresh()
  void refreshWeek().catch(() => undefined)
})

async function onSubmit(payload: LogCreatePayload) {
  saving.value = true
  try {
    await create(payload)
    if (payload.type === 'done') fireConfetti()
    toast.push('记录已保存')
  } catch (err) {
    toast.pushError(err, '保存失败')
  } finally {
    saving.value = false
  }
}

const editing = ref<LogEntry | null>(null)

// 快速记录默认收起；空态 CTA 展开并聚焦标题
const expanded = ref(false)
const quickForm = ref<InstanceType<typeof LogForm> | null>(null)

function startFirstRecord() {
  expanded.value = true
  void nextTick(() => quickForm.value?.focusTitle())
}

async function onSave(payload: LogCreatePayload) {
  if (!editing.value) return
  saving.value = true
  try {
    await update(editing.value.id, payload)
    toast.push('记录已更新')
    editing.value = null
  } catch (err) {
    toast.pushError(err, '更新失败')
  } finally {
    saving.value = false
  }
}

async function onRemove(id: number) {
  if (!window.confirm('确定删除这条记录吗？')) return
  try {
    await remove(id)
    toast.push('记录已删除', 'info')
  } catch (err) {
    toast.pushError(err, '删除失败')
  }
}

async function onTimer(log: LogEntry) {
  try {
    if (log.start_time && !log.end_time) {
      const stopped = await stopTimer(log.id)
      toast.push(`计时结束，本段专注 ${stopped.duration_min} 分钟`, 'info')
    } else {
      await startTimer(log.id)
      toast.push('计时开始，专注当下', 'info')
    }
  } catch (err) {
    toast.pushError(err, '计时操作失败')
  }
}

async function onSubtaskAdd(logId: number, title: string) {
  try {
    await addSubtask(logId, title)
  } catch (err) {
    toast.pushError(err, '子任务添加失败')
  }
}

async function onSubtaskToggle(logId: number, subtaskId: number, done: boolean) {
  try {
    await toggleSubtask(logId, subtaskId, done)
  } catch (err) {
    toast.pushError(err, '子任务更新失败')
  }
}

async function onSubtaskRemove(logId: number, subtaskId: number) {
  try {
    await removeSubtask(logId, subtaskId)
  } catch (err) {
    toast.pushError(err, '子任务删除失败')
  }
}
</script>

<template>
  <div ref="pageEl" class="grid gap-4 lg:grid-cols-12" data-reveal-root>
    <section class="grid grid-cols-2 gap-4 lg:col-span-12 xl:grid-cols-5">
      <div data-reveal>
        <StatCard label="已完成" :value="doneCount" icon="✓" tone="success" />
      </div>
      <div data-reveal>
        <StatCard label="进行中" :value="doingCount" icon="◐" tone="primary" />
      </div>
      <div data-reveal>
        <StatCard label="待办" :value="todoCount" icon="○" tone="warning" />
      </div>
      <div data-reveal>
        <StatCard label="阻塞" :value="blockedCount" icon="!" tone="danger" />
      </div>
      <div data-reveal class="col-span-2 xl:col-span-1">
        <StatCard label="今日专注" :value="focusLabel" icon="⏱" tone="primary" />
      </div>
    </section>

    <div class="lg:col-span-8" data-reveal>
      <BriefingCard class="h-full" />
    </div>

    <div class="lg:col-span-4" data-reveal>
      <FocusTimer class="h-full" />
    </div>

    <GlassCard :level="2" class="p-5 lg:col-span-8 lg:row-span-2" data-reveal>
      <div class="mb-4 flex items-center justify-between">
        <h3 class="card-title">今日概览</h3>
        <span class="text-xs section-muted">共 {{ stats?.total ?? 0 }} 条</span>
      </div>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="72px" />
        <Skeleton height="72px" />
      </div>

      <div v-else-if="!todayLogs.length" class="empty-state">
        <svg
          width="40"
          height="40"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.2"
          stroke-linecap="round"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="9" />
          <circle cx="12" cy="12" r="3.5" />
          <path d="M12 3v3M12 18v3M3 12h3M18 12h3" />
        </svg>
        <p class="m-0">今天还没有记录，从第一条开始吧</p>
        <button class="btn-glow btn-primary btn-sm" type="button" @click="startFirstRecord">
          记下第一条
        </button>
      </div>

      <div v-else class="flex flex-col gap-2">
        <LogCard
          v-for="(log, i) in todayLogs"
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
    </GlassCard>

    <GlassCard :level="2" class="p-5 lg:col-span-4" data-reveal>
      <div class="mb-4 flex items-center justify-between">
        <h3 class="card-title">快速记录</h3>
        <button
          :class="['expand-toggle', { open: expanded }]"
          type="button"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          {{ expanded ? '收起' : '更多选项' }}
          <svg
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2.2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>
      </div>
      <LogForm ref="quickForm" :minimal="!expanded" :loading="saving" @submit="onSubmit" />
    </GlassCard>

    <GlassCard :level="2" class="p-5 lg:col-span-4" data-reveal>
      <h3 class="card-title mb-4">状态分布</h3>
      <TypeDonut :by-type="weekByType" />
    </GlassCard>

    <section ref="chartsEl" class="lg:col-span-12" data-reveal-root>
      <GlassCard :level="2" class="p-5" data-reveal>
        <div class="mb-4 flex items-center justify-between">
          <h3 class="card-title">近七日趋势</h3>
          <span class="text-xs section-muted">本周专注 {{ formatDuration(weekStats?.focus_total ?? 0) || '0m' }}</span>
        </div>
        <TrendChart :days="weekDays" />
      </GlassCard>
    </section>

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
