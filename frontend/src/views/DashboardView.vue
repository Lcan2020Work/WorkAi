<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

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
import { useToastStore } from '@/stores/toast'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import { fireConfetti } from '@/utils/fx'
import { formatDuration } from '@/utils/logMeta'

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

const doneCount = useCountUp(computed(() => stats.value?.by_type.done ?? 0))
const doingCount = useCountUp(computed(() => stats.value?.by_type.doing ?? 0))
const todoCount = useCountUp(computed(() => stats.value?.by_type.todo ?? 0))
const blockedCount = useCountUp(computed(() => stats.value?.by_type.blocked ?? 0))

const focusLabel = computed(() => formatDuration(stats.value?.focus_min ?? 0) || '0m')
const weekDays = computed(() => weekStats.value?.days ?? [])
const weekByType = computed(() => weekStats.value?.by_type ?? ({
  done: 0,
  doing: 0,
  todo: 0,
  blocked: 0,
  note: 0,
} as Record<LogType, number>))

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
    toast.push(err instanceof Error ? err.message : '保存失败', 'danger')
  } finally {
    saving.value = false
  }
}

const editing = ref<LogEntry | null>(null)

async function onSave(payload: LogCreatePayload) {
  if (!editing.value) return
  saving.value = true
  try {
    await update(editing.value.id, payload)
    toast.push('记录已更新')
    editing.value = null
  } catch (err) {
    toast.push(err instanceof Error ? err.message : '更新失败', 'danger')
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
    toast.push(err instanceof Error ? err.message : '删除失败', 'danger')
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
    toast.push(err instanceof Error ? err.message : '计时操作失败', 'danger')
  }
}

async function onSubtaskAdd(logId: number, title: string) {
  try {
    await addSubtask(logId, title)
  } catch {
    toast.push('子任务添加失败', 'danger')
  }
}

async function onSubtaskToggle(logId: number, subtaskId: number, done: boolean) {
  try {
    await toggleSubtask(logId, subtaskId, done)
  } catch {
    toast.push('子任务更新失败', 'danger')
  }
}

async function onSubtaskRemove(logId: number, subtaskId: number) {
  try {
    await removeSubtask(logId, subtaskId)
  } catch {
    toast.push('子任务删除失败', 'danger')
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <section class="grid grid-cols-2 gap-4 xl:grid-cols-5">
      <div class="stagger-in" style="--i: 0">
        <StatCard label="已完成" :value="doneCount" icon="✓" tone="success" />
      </div>
      <div class="stagger-in" style="--i: 1">
        <StatCard label="进行中" :value="doingCount" icon="◐" tone="primary" />
      </div>
      <div class="stagger-in" style="--i: 2">
        <StatCard label="待办" :value="todoCount" icon="○" tone="warning" />
      </div>
      <div class="stagger-in" style="--i: 3">
        <StatCard label="阻塞" :value="blockedCount" icon="!" tone="danger" />
      </div>
      <div class="stagger-in col-span-2 xl:col-span-1" style="--i: 4">
        <StatCard label="今日专注" :value="focusLabel" icon="⏱" tone="primary" />
      </div>
    </section>

    <div class="stagger-in" style="--i: 5">
      <BriefingCard />
    </div>

    <section class="grid gap-6 lg:grid-cols-[1.5fr_1fr]">
      <GlassCard :level="2" class="stagger-in p-6" style="--i: 6">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="m-0 text-base font-semibold">今日概览</h3>
          <span class="text-xs section-muted">共 {{ stats?.total ?? 0 }} 条</span>
        </div>

        <div v-if="loading" class="flex flex-col gap-3">
          <Skeleton height="72px" />
          <Skeleton height="72px" />
        </div>

        <div v-else-if="!todayLogs.length" class="empty-state">
          <svg
            width="56"
            height="56"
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
          <p class="m-0">今天还没有记录，在右侧开始你的第一条记录吧</p>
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

      <div class="flex flex-col gap-6">
        <GlassCard :level="2" class="stagger-in p-6" style="--i: 7">
          <h3 class="mb-4 mt-0 text-base font-semibold">快速记录</h3>
          <LogForm :loading="saving" @submit="onSubmit" />
        </GlassCard>

        <div class="stagger-in" style="--i: 8">
          <FocusTimer />
        </div>
      </div>
    </section>

    <section class="grid gap-6 lg:grid-cols-[1.6fr_1fr]">
      <GlassCard :level="2" class="stagger-in p-6" style="--i: 9">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="m-0 text-base font-semibold">近七日趋势</h3>
          <span class="text-xs section-muted">本周专注 {{ formatDuration(weekStats?.focus_total ?? 0) || '0m' }}</span>
        </div>
        <TrendChart :days="weekDays" />
      </GlassCard>

      <GlassCard :level="2" class="stagger-in p-6" style="--i: 10">
        <h3 class="mb-4 mt-0 text-base font-semibold">状态分布</h3>
        <TypeDonut :by-type="weekByType" />
      </GlassCard>
    </section>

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
  </div>
</template>
