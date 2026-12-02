<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'

import BriefingCard from '@/components/business/BriefingCard.vue'
import FocusTimer from '@/components/business/FocusTimer.vue'
import LogCard from '@/components/business/LogCard.vue'
import LogForm from '@/components/business/LogForm.vue'
import TrendChart from '@/components/business/TrendChart.vue'
import TypeDonut from '@/components/business/TypeDonut.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useCountUp } from '@/composables/useCountUp'
import { useLogs } from '@/composables/useLogs'
import { useReveal } from '@/composables/useReveal'
import { useToastStore } from '@/stores/toast'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import { prettyDate, todayStr } from '@/utils/date'
import { fireConfetti } from '@/utils/fx'
import { formatDuration, LOG_TYPE_META } from '@/utils/logMeta'
import { getFxTier, gsap, modalEnter, modalLeave } from '@/utils/motion'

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

// 页面级 GSAP 入场编排：首屏 stagger，脉搏面板进入视口再播放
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

/* ---------- 指挥舱甲板：问候 + 完成率大环 + 遥测数据带 ---------- */
const greeting = computed(() => {
  const h = new Date().getHours()
  if (h < 6) return '夜深了'
  if (h < 12) return '早上好'
  if (h < 18) return '下午好'
  return '晚上好'
})
const dateLine = computed(() => prettyDate(todayStr()))
const total = computed(() => stats.value?.total ?? 0)
const pct = computed(() =>
  total.value ? Math.round(((stats.value?.by_type.done ?? 0) / total.value) * 100) : 0,
)
const pctCount = useCountUp(pct)
const motto = computed(() =>
  total.value === 0
    ? '驾驶舱已就绪，等待你的第一条记录'
    : `已关闭 ${stats.value?.by_type.done ?? 0} 项 · 先做难而重要的事`,
)

const telemetry = computed(() => [
  { key: 'done', label: '已完成', value: doneCount.value, tone: 'success', raw: stats.value?.by_type.done ?? 0 },
  { key: 'doing', label: '进行中', value: doingCount.value, tone: 'primary', raw: stats.value?.by_type.doing ?? 0 },
  { key: 'todo', label: '待办', value: todoCount.value, tone: 'warning', raw: stats.value?.by_type.todo ?? 0 },
  { key: 'blocked', label: '阻塞', value: blockedCount.value, tone: 'danger', raw: stats.value?.by_type.blocked ?? 0 },
])

function barWidth(raw: number): string {
  if (!total.value || !raw) return '0%'
  return `${Math.max((raw / total.value) * 100, 6)}%`
}

// 完成率环：GSAP 驱动 stroke-dashoffset，off 级直接赋值
const R = 62
const C = 2 * Math.PI * R
const ringBar = ref<SVGCircleElement | null>(null)

watch(pct, (p) => {
  const bar = ringBar.value
  if (!bar) return
  const offset = C * (1 - p / 100)
  if (getFxTier() === 'off') {
    bar.setAttribute('stroke-dashoffset', String(offset))
    return
  }
  gsap.to(bar, {
    attr: { 'stroke-dashoffset': offset },
    duration: 0.9,
    ease: 'power3.out',
    overwrite: true,
  })
})

onMounted(() => {
  ringBar.value?.setAttribute('stroke-dasharray', String(C))
  ringBar.value?.setAttribute('stroke-dashoffset', String(C * (1 - pct.value / 100)))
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
  <div ref="pageEl" class="cockpit" data-reveal-root>
    <!-- 甲板：开放式布局（无卡片），大环 + 遥测带是视觉锚点 -->
    <section class="deck" data-reveal>
      <div class="deck-main">
        <div class="deck-ring-wrap">
          <svg viewBox="0 0 140 140" class="deck-ring" aria-hidden="true">
            <defs>
              <linearGradient id="deck-grad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stop-color="var(--primary)" />
                <stop offset="100%" stop-color="var(--accent)" />
              </linearGradient>
            </defs>
            <circle cx="70" cy="70" :r="R" class="deck-ring-track" />
            <circle
              ref="ringBar"
              cx="70"
              cy="70"
              :r="R"
              class="deck-ring-bar"
              stroke="url(#deck-grad)"
              transform="rotate(-90 70 70)"
            />
          </svg>
          <div class="deck-ring-center">
            <span class="deck-pct">{{ pctCount }}<i>%</i></span>
            <span class="deck-pct-label">今日完成率</span>
          </div>
        </div>

        <div class="deck-info">
          <div class="deck-hello">{{ greeting }} · {{ dateLine }}</div>
          <h2 class="deck-motto">{{ motto }}</h2>
          <div class="deck-telemetry">
            <div v-for="t in telemetry" :key="t.key" class="tele-item">
              <span class="tele-top">
                <i class="tele-dot" :style="{ background: `var(--${t.tone})` }"></i>
                {{ t.label }}
              </span>
              <span class="tele-value">{{ t.value }}</span>
              <span class="tele-bar">
                <i :style="{ width: barWidth(t.raw), background: `var(--${t.tone})` }"></i>
              </span>
            </div>
            <div class="tele-item">
              <span class="tele-top">
                <i class="tele-dot" style="background: var(--accent)"></i>
                今日专注
              </span>
              <span class="tele-value">{{ focusLabel }}</span>
              <span class="tele-bar"><i style="width: 0%"></i></span>
            </div>
          </div>
        </div>
      </div>

      <BriefingCard class="deck-brief h-full" />
    </section>

    <!-- 工作区：左侧时间线馈流（浅玻璃），右侧功能栏（重玻璃） -->
    <section class="workzone">
      <GlassCard :level="1" class="feed-panel p-5" data-reveal>
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">今日任务</h3>
          <span class="zone-meta">共 {{ total }} 条</span>
          <RouterLink class="zone-link" to="/tasks/today">全部 →</RouterLink>
        </header>

        <div v-if="loading" class="flex flex-col gap-3">
          <Skeleton height="72px" />
          <Skeleton height="72px" />
        </div>

        <div v-else-if="!todayLogs.length" class="empty-state">
          <div class="radar" aria-hidden="true"><span class="radar-core"></span></div>
          <p class="m-0">雷达上没有信号——今天还没有记录</p>
          <button class="btn-glow btn-primary btn-sm" type="button" @click="startFirstRecord">
            记下第一条
          </button>
        </div>

        <div v-else class="feed">
          <div
            v-for="(log, i) in todayLogs"
            :key="log.id"
            :class="['feed-row', `tone-${LOG_TYPE_META[log.type].tone}`, 'stagger-in']"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <LogCard
              :log="log"
              show-actions
              @edit="editing = $event"
              @remove="onRemove"
              @timer="onTimer"
              @subtask-add="onSubtaskAdd"
              @subtask-toggle="onSubtaskToggle"
              @subtask-remove="onSubtaskRemove"
            />
          </div>
        </div>
      </GlassCard>

      <aside class="rail">
        <GlassCard :level="2" class="capture-panel p-5" data-reveal>
          <header class="zone-head">
            <span class="zone-tick" aria-hidden="true"></span>
            <h3 class="zone-title">快速记录</h3>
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
          </header>
          <LogForm ref="quickForm" :minimal="!expanded" :loading="saving" @submit="onSubmit" />
        </GlassCard>

        <div data-reveal>
          <FocusTimer />
        </div>
      </aside>
    </section>

    <!-- 本周脉搏：趋势 + 分布合并为一块宽幅面板 -->
    <section ref="chartsEl" data-reveal-root>
      <GlassCard :level="2" class="p-5" data-reveal>
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">本周脉搏</h3>
          <span class="zone-meta">
            本周专注 {{ formatDuration(weekStats?.focus_total ?? 0) || '0m' }}
          </span>
        </header>
        <div class="pulse-grid">
          <div class="pulse-trend">
            <TrendChart :days="weekDays" />
          </div>
          <div class="pulse-donut">
            <TypeDonut :by-type="weekByType" />
          </div>
        </div>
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