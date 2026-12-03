<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import client from '@/api/client'
import BriefingCard from '@/components/business/BriefingCard.vue'
import FocusTimer from '@/components/business/FocusTimer.vue'
import LogCard from '@/components/business/LogCard.vue'
import LogForm from '@/components/business/LogForm.vue'
import TrendChart from '@/components/business/TrendChart.vue'
import TypeDonut from '@/components/business/TypeDonut.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import HudGauges from '@/components/ui/HudGauges.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import SigScope from '@/components/ui/SigScope.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useCountUp } from '@/composables/useCountUp'
import { useLogs } from '@/composables/useLogs'
import { useReveal } from '@/composables/useReveal'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import type { HudSegment, ScopeItem } from '@/types/hud'
import { prettyDate, todayStr } from '@/utils/date'
import { fireConfetti, openKeymap, SYNC_OPEN_EVENT } from '@/utils/fx'
import { formatDuration, LOG_TYPE_META } from '@/utils/logMeta'
import {
  EASE_OUT,
  FX_TIER_EVENT,
  getFxTier,
  gsap,
  modalEnter,
  modalLeave,
  setFxTier,
} from '@/utils/motion'
import { isSoundOn, playSound, setSoundOn, SOUND_EVENT } from '@/utils/sound'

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
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')

/* 六轮系统灯条：链路/库日志模式/特效级/离线队列/阻塞 实时遥测 */
const offline = useOfflineStore()
const linkOk = computed(() => offline.online && offline.backendUp !== false)
const blockedRaw = computed(() => stats.value?.by_type?.blocked ?? 0)
const fxTier = ref(getFxTier())
const dbJournal = ref('…')
const soundOn = ref(isSoundOn())

function onSound() {
  soundOn.value = isSoundOn()
}

function onFxTier() {
  fxTier.value = getFxTier()
}

const router = useRouter()

/* 灯条即操控：链路=立即同步、FX=循环特效级、OUTBOX=开同步面板、BLK=跳今日任务 */
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  { key: 'db', label: `DB·${dbJournal.value}`, title: '数据库日志模式' },
  {
    key: 'fx',
    label: `FX·${fxTier.value.toUpperCase()}`,
    action: true,
    title: '点击循环特效级 FULL→LITE→OFF',
  },
  {
    key: 'outbox',
    label: `OUTBOX·${offline.pending}`,
    tone: offline.pending ? 'warn' : undefined,
    action: true,
    title: '打开同步面板',
  },
  {
    key: 'blk',
    label: `BLK·${blockedRaw.value}`,
    tone: blockedRaw.value ? 'bad' : undefined,
    beacon: blockedRaw.value > 0,
    action: true,
    title: '查看今日任务',
  },
  { key: 'keys', label: 'KEYS·H', action: true, title: '键盘操控表（H / ?）' },
  {
    key: 'snd',
    label: `SND·${soundOn.value ? 'ON' : 'OFF'}`,
    action: true,
    title: '音效反馈开关（M）',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') {
    void offline.flush(true).then(() => offline.refreshState())
    toast.push('同步指令已下达', 'info')
  } else if (key === 'fx') {
    const next = fxTier.value === 'full' ? 'lite' : fxTier.value === 'lite' ? 'off' : 'full'
    setFxTier(next)
    toast.push(`特效级已切换 ${next.toUpperCase()}`, 'info')
  } else if (key === 'outbox') {
    window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
  } else if (key === 'blk') {
    void router.push('/tasks/today')
  } else if (key === 'keys') {
    openKeymap()
  } else if (key === 'snd') {
    const on = !isSoundOn()
    setSoundOn(on)
    toast.push(on ? '音效反馈已开启' : '音效反馈已静音', 'info')
    if (on) playSound('toggle')
  }
}

/* 信号示波镜：五状态 blip 按固定方位分布，尺寸随数量增长 */
const SCOPE_POS = [
  { key: 'done', label: '已完成', tone: 'success' },
  { key: 'doing', label: '进行中', tone: 'primary' },
  { key: 'todo', label: '待办', tone: 'warning' },
  { key: 'blocked', label: '阻塞', tone: 'danger' },
  { key: 'note', label: '备注', tone: 'neutral' },
] as const

const scopeItems = computed<ScopeItem[]>(() =>
  SCOPE_POS.map((p) => ({ ...p, count: stats.value?.by_type?.[p.key] ?? 0 })),
)

/* 十轮告警联动：阻塞新增联动 alert 音效；任一告警在则仪表 bench 框线转红 */
watch(blockedRaw, (n, old) => {
  if (n > (old ?? 0)) playSound('alert')
})
const gaugesHot = computed(
  () =>
    blockedRaw.value > 0 ||
    !linkOk.value ||
    offline.failedOps.length > 0 ||
    offline.conflictOps.length > 0,
)

// 页面级 GSAP 入场编排：首屏 stagger，脉搏面板进入视口再播放
const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)
const chartsEl = ref<HTMLElement | null>(null)
useReveal(chartsEl, { scroll: true })

const doneCount = useCountUp(computed(() => stats.value?.by_type?.done ?? 0))
const doingCount = useCountUp(computed(() => stats.value?.by_type?.doing ?? 0))
const todoCount = useCountUp(computed(() => stats.value?.by_type?.todo ?? 0))
const blockedCount = useCountUp(computed(() => stats.value?.by_type?.blocked ?? 0))

const focusLabel = computed(() => formatDuration(stats.value?.focus_min ?? 0) || '0m')
const weekDays = computed(() => weekStats.value?.days ?? [])
/* 九轮仪表 bench：周负载柱图取每日记录数 */
const weekTotals = computed(() => weekDays.value.map((d) => d.total))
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

/* 驾驶舱实时时钟：跳秒遥测，卸载清定时器 */
const clock = ref('')
let clockTimer: number | undefined

function tickClock() {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  clock.value = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
const total = computed(() => stats.value?.total ?? 0)
const pct = computed(() =>
  total.value ? Math.round(((stats.value?.by_type?.done ?? 0) / total.value) * 100) : 0,
)
const pctCount = useCountUp(pct)
const motto = computed(() =>
  total.value === 0
    ? '驾驶舱已就绪，等待你的第一条记录'
    : `已关闭 ${stats.value?.by_type?.done ?? 0} 项 · 先做难而重要的事`,
)

const telemetry = computed(() => [
  { key: 'done', label: '已完成', value: doneCount.value, tone: 'success', raw: stats.value?.by_type?.done ?? 0 },
  { key: 'doing', label: '进行中', value: doingCount.value, tone: 'primary', raw: stats.value?.by_type?.doing ?? 0 },
  { key: 'todo', label: '待办', value: todoCount.value, tone: 'warning', raw: stats.value?.by_type?.todo ?? 0 },
  { key: 'blocked', label: '阻塞', value: blockedCount.value, tone: 'danger', raw: stats.value?.by_type?.blocked ?? 0 },
])

function barWidth(raw: number): string {
  if (!total.value || !raw) return '0%'
  return `${Math.max((raw / total.value) * 100, 6)}%`
}

// 完成率环：GSAP 驱动 stroke-dashoffset，off 级直接赋值
const R = 62
const C = 2 * Math.PI * R
const ringBar = ref<SVGCircleElement | null>(null)
const pulseBar = ref<SVGCircleElement | null>(null)
const pctEl = ref<HTMLElement | null>(null)

watch(pct, (p, old) => {
  const bar = ringBar.value
  if (!bar) return
  const offset = C * (1 - p / 100)
  if (getFxTier() === 'off') {
    bar.setAttribute('stroke-dashoffset', String(offset))
  } else {
    gsap.to(bar, {
      attr: { 'stroke-dashoffset': offset },
      duration: 0.9,
      ease: 'power3.out',
      overwrite: true,
    })
  }
  // 达标脉冲：首次到 100% 时扩散波 + 中心数字弹跳
  if (p === 100 && (old ?? 0) < 100) fireCompletePulse()
})

function fireCompletePulse() {
  if (getFxTier() === 'off') return
  const pulse = pulseBar.value
  if (pulse) {
    gsap.fromTo(
      pulse,
      { scale: 1, opacity: 0.75 },
      {
        scale: 1.5,
        opacity: 0,
        duration: 0.9,
        ease: 'power2.out',
        svgOrigin: '70 70',
        repeat: 1,
        repeatDelay: 0.12,
        overwrite: true,
      },
    )
  }
  if (pctEl.value) {
    gsap.fromTo(
      pctEl.value,
      { scale: 1 },
      { scale: 1.14, duration: 0.22, ease: 'power2.out', yoyo: true, repeat: 1, clearProps: 'transform' },
    )
  }
}

onMounted(() => {
  ringBar.value?.setAttribute('stroke-dasharray', String(C))
  ringBar.value?.setAttribute('stroke-dashoffset', String(C * (1 - pct.value / 100)))
  void refresh()
  void refreshWeek().catch(() => undefined)
  tickClock()
  clockTimer = window.setInterval(tickClock, 1000)
  window.addEventListener(FX_TIER_EVENT, onFxTier)
  window.addEventListener(SOUND_EVENT, onSound)
  client
    .get<{ database?: { journal_mode?: string } }>('/health')
    .then((r) => {
      dbJournal.value = String(r.data?.database?.journal_mode ?? '—').toUpperCase()
    })
    .catch(() => {
      dbJournal.value = 'DOWN'
    })

  // 驾驶舱上电：HUD 读数滑入 + 大环弹性缩放（off 级跳过）
  if (isCockpit.value && getFxTier() !== 'off' && pageEl.value) {
    const hud = pageEl.value.querySelector('.hud-readout')
    const ring = pageEl.value.querySelector('.deck-ring-wrap')
    if (hud) {
      gsap.from(hud, {
        opacity: 0,
        x: -12,
        duration: 0.5,
        ease: EASE_OUT,
        delay: 0.15,
        clearProps: 'opacity,transform',
      })
    }
    if (ring) {
      gsap.from(ring, {
        scale: 0.86,
        opacity: 0,
        duration: 0.7,
        ease: 'back.out(1.6)',
        delay: 0.1,
        clearProps: 'opacity,transform',
      })
    }
    // 灯条逐段上电 + 示波镜弹性展开
    const segs = pageEl.value.querySelectorAll('.hud-sysbar .hud-seg')
    if (segs.length) {
      gsap.from(segs, {
        opacity: 0,
        y: 6,
        duration: 0.4,
        stagger: 0.06,
        ease: EASE_OUT,
        delay: 0.3,
        clearProps: 'opacity,transform',
      })
    }
    const scope = pageEl.value.querySelector('.deck-scope')
    if (scope) {
      gsap.from(scope, {
        scale: 0.8,
        opacity: 0,
        duration: 0.6,
        ease: 'back.out(1.5)',
        delay: 0.2,
        clearProps: 'opacity,transform',
      })
    }
  }
})

onBeforeUnmount(() => {
  window.clearInterval(clockTimer)
  window.removeEventListener(FX_TIER_EVENT, onFxTier)
  window.removeEventListener(SOUND_EVENT, onSound)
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
        <div :class="['deck-ring-wrap', { 'is-complete': pct === 100 }]">
          <svg viewBox="0 0 140 140" class="deck-ring" aria-hidden="true">
            <defs>
              <linearGradient id="deck-grad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stop-color="var(--primary)" />
                <stop offset="100%" stop-color="var(--accent)" />
              </linearGradient>
            </defs>
            <circle cx="70" cy="70" :r="R" class="deck-ring-track" />
            <circle cx="70" cy="70" r="69" class="deck-ring-ticks" />
            <circle
              ref="ringBar"
              cx="70"
              cy="70"
              :r="R"
              class="deck-ring-bar"
              stroke="url(#deck-grad)"
              transform="rotate(-90 70 70)"
            />
            <circle ref="pulseBar" cx="70" cy="70" :r="R" class="deck-ring-pulse" />
          </svg>
          <div class="deck-ring-center">
            <span ref="pctEl" class="deck-pct">{{ pctCount }}<i>%</i></span>
            <span class="deck-pct-label">今日完成率</span>
          </div>
        </div>

        <SigScope
          v-if="isCockpit"
          :items="scopeItems"
          label="SIG·SCOPE"
          @select="router.push('/tasks/today')"
        />

        <div class="deck-info">
          <div v-if="isCockpit" class="hud-readout">
            <span class="hud-dot" aria-hidden="true"></span>
            <span>SYS·ONLINE</span>
            <span class="hud-seg hud-seg-accent">MODE·COCKPIT</span>
            <span class="hud-seg">{{ dateLine }}</span>
            <span class="hud-seg hud-clock">{{ clock }}</span>
          </div>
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
          <HudSysbar v-if="isCockpit" :segments="sysSegments" @select="onSysSelect" />
        </div>
      </div>

      <BriefingCard class="deck-brief h-full" />
    </section>

    <!-- 九轮仪表 bench：专注计量 / 同步队列灯 / 周负载 / 会话 uptime -->
    <HudGauges
      v-if="isCockpit"
      :focus-min="stats?.focus_min ?? 0"
      :pending="offline.pending"
      :failed="offline.failedOps.length"
      :conflicts="offline.conflictOps.length"
      :behind="offline.behind"
      :week="weekTotals"
      :hot="gaugesHot"
      @sync="onSysSelect('outbox')"
    />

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