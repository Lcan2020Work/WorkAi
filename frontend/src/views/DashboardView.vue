<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import client, { isQueuedError } from '@/api/client'
import {
  createTask,
  deleteTask,
  updateTask,
  startTimer,
  stopTimer,
  addSubtask,
  updateSubtask,
  removeSubtask,
} from '@/api/tasks'
import BriefingCard from '@/components/business/BriefingCard.vue'
import FocusTimer from '@/components/business/FocusTimer.vue'
import GrowthMetrics from '@/components/business/GrowthMetrics.vue'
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
import { useReveal } from '@/composables/useReveal'
import { useViewMode } from '@/composables/useViewMode'
import { useAlertHistoryStore } from '@/stores/alerts'
import { useEntityCacheStore, isLocalRow } from '@/stores/entityCache'
import { useOfflineStore } from '@/stores/offline'
import { useOverviewStore } from '@/stores/overview'
import { useTaskStore } from '@/stores/task'
import { useToastStore } from '@/stores/toast'
import { cardData, type CardState, type OverviewCardKey, type Unavailable } from '@/types/overview'
import type { LogCreatePayload, LogEntry } from '@/types/log'
import type { HudSegment, ScopeItem } from '@/types/hud'
import { prettyDate, prettyTime, todayStr } from '@/utils/date'
import { fireConfetti, openKeymap, SYNC_OPEN_EVENT } from '@/utils/fx'
import { formatDuration, LOG_TYPE_META } from '@/utils/logMeta'
import { OUTCOME_LABELS } from '@/utils/taskMeta'
import { createFromLogPayload, patchFromLogPayload, taskToLogEntry } from '@/utils/taskAdapter'
import {
  EASE_OUT,
  FX_TIER_EVENT,
  getFxTier,
  gsap,
  modalEnter,
  modalLeave,
  setFxTier,
} from '@/utils/motion'
import {
  cycleVolume,
  getVolumeLevel,
  playSound,
  SOUND_EVENT,
  volumeLabel,
  volumeToast,
} from '@/utils/sound'

/**
 * 今日任务 feed（B3 / D-8）：读写同切 `/tasks`。适配产物的 id 是 **task id**，
 * 拿它打 legacy `/logs` 写接口会命中错误实体——写操作一律走 api/tasks。
 * B5（D-10）：FocusTimer 已切 tasks，legacy 只剩模板链路（物化留双写桥）。
 */
const taskStore = useTaskStore()
const todayLogs = computed(() => taskStore.todayTasks.map(taskToLogEntry))
const loading = computed(() => taskStore.loading)
const toast = useToastStore()
const saving = ref(false)
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')

/* 六轮系统灯条：链路/库日志模式/特效级/离线队列/阻塞 实时遥测 */
const offline = useOfflineStore()
/** /overview 读数（M1 切读路径）。B3 起 feed 也走 /tasks，legacy stats 在本页退役。 */
const ov = useOverviewStore()
/** B6 / TD-13：实体缓存，写入后镜像服务端响应，避免重拉列表。 */
const cache = useEntityCacheStore()
const linkOk = computed(() => offline.online && offline.backendUp !== false)
/** 状态分布（§四.8 / D-7）：遥测带/SigScope/BLK/周分布环都吃它，不再用 legacy by_type。 */
const statusCounts = computed(() => cardData(ov.statusCounts ?? undefined))
const todayMix = computed(() => statusCounts.value?.today ?? null)
const weekMix = computed(() => statusCounts.value?.week ?? null)
/** status_counts 不可用时读数显「—」，绝不拿 0 顶替（§三 规则 2）。 */
const mixKnown = computed(() => todayMix.value !== null)
const blockedRaw = computed(() => todayMix.value?.by_status.blocked ?? 0)
const fxTier = ref(getFxTier())
const dbJournal = ref('…')
const soundLevel = ref(getVolumeLevel())
const alertHistory = useAlertHistoryStore()

function onSound() {
  soundLevel.value = getVolumeLevel()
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
    label: `BLK·${mixKnown.value ? blockedRaw.value : '—'}`,
    tone: blockedRaw.value ? 'bad' : undefined,
    beacon: blockedRaw.value > 0,
    action: true,
    title: '查看今日任务',
  },
  { key: 'keys', label: 'KEYS·H', action: true, title: '键盘操控表（H / ?）' },
  {
    key: 'snd',
    label: `SND·${volumeLabel(soundLevel.value)}`,
    action: true,
    title: `音效音量 ${volumeLabel(soundLevel.value)} · 点击或按 M 循环（OFF → 1/3 → 2/3 → 3/3）`,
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
    const level = cycleVolume()
    toast.push(volumeToast(level), 'info')
    if (level > 0) playSound('toggle')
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
  // 不可用时全 0 → 示波镜无 blip（无信号），不伪造数字
  SCOPE_POS.map((p) => ({ ...p, count: todayMix.value?.by_status[p.key] ?? 0 })),
)

/* 十轮告警联动：阻塞新增联动 alert 音效，并同步记入告警历史（BLK raised/cleared） */
watch(blockedRaw, (n, old) => {
  const prevCount = old ?? 0
  if (n > prevCount) {
    alertHistory.record({ key: 'blk', label: `BLK·${n}`, change: 'raised' })
    playSound('alert')
  } else if (n === 0 && prevCount > 0) {
    alertHistory.record({ key: 'blk', label: `BLK·${prevCount}`, change: 'cleared' })
  }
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

const doneCount = useCountUp(computed(() => todayMix.value?.by_status.done ?? 0))
const doingCount = useCountUp(computed(() => todayMix.value?.by_status.doing ?? 0))
const todoCount = useCountUp(computed(() => todayMix.value?.by_status.todo ?? 0))
const blockedCount = useCountUp(computed(() => todayMix.value?.by_status.blocked ?? 0))

const focusLabel = computed(() =>
  mixKnown.value ? formatDuration(todayMix.value?.focus_min ?? 0) || '0m' : '—',
)
/** 周柱图/趋势吃 `week_rate.trend`（自然周，与大环同源），不再用 legacy /stats/week。 */
const weekDays = computed(() => cardData(ov.cards?.week_rate)?.trend ?? [])
/* 九轮仪表 bench：周负载柱图取每日任务数（分母排 note/archived，§四.5） */
const weekTotals = computed(() => weekDays.value.map((d) => d.total))
/** 周分布环吃 status_counts.week（含 note 五态）；与 week_rate 分母用途不同，禁止对账。 */
const weekByType = computed(
  () => weekMix.value?.by_status ?? { done: 0, doing: 0, todo: 0, blocked: 0, note: 0 },
)

/* ---------- 指挥舱甲板：问候 + 完成率大环 + 遥测数据带 ---------- */
const greeting = computed(() => {
  const h = new Date().getHours()
  if (h < 6) return '夜深了'
  if (h < 12) return '早上好'
  if (h < 18) return '下午好'
  return '晚上好'
})
// 快照基准日优先（§五.4）；首份快照未拉到前暂用浏览器今天，拉到后自动校准
const dateLine = computed(() => prettyDate(ov.snapDate ?? todayStr()))

/* 驾驶舱实时时钟：跳秒遥测，卸载清定时器 */
const clock = ref('')
let clockTimer: number | undefined

function tickClock() {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  clock.value = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
/** feed 头「共 N 条」：/tasks meta.total（work_date=快照日、排 archived），与 status_counts.today.total 对账（锚点 5c）。未拉到显「—」。 */
const total = computed(() => taskStore.todayTotal)

/**
 * 卡片不可用时怎么说。两种成因必须分开（§三 规则 2 / D-4）：里程碑未到≠取数失败，
 * 且读数恒为「—」——**绝不拿 0 顶替**，那是把「没接上」伪装成「没有」。
 */
function unavailableText(card: Unavailable): string {
  if (card.error) return `取数失败 · ${card.error.details?.card ?? '本卡'}`
  return `${card.reason || '后续里程碑'} 起提供`
}

const weekCard = computed(() => cardData(ov.cards?.week_rate))
const quoteCard = computed(() => cardData(ov.cards?.quote))

/**
 * 环 = §四.5 本周完成率，直接吃服务端的 `rate`，**前端不做任何除法**（§五.3）。
 *
 * 原来这里算的是 `by_type.done / total`（16.7%）：分母把 `note`（随笔）也算进去了，
 * 而 §四.1 已定「`OPEN` 不含 note」——legacy 写法会系统性压低完成率。
 * 改名「本周」不是换皮：契约里**没有**「今日完成率」这个字段（§二.1 九张卡不含它），
 * 要保住日粒度得先扩契约并拍板今日分母，那一刀记在 §十二，不在本轮。
 */
const pct = computed(() => {
  const r = weekCard.value?.rate
  return r == null ? 0 : Math.round(r * 100)
})
/** 无分母（rate=null）与取数失败都要显式成「—」，不能让 0% 冒充。 */
const rateKnown = computed(() => weekCard.value?.rate != null)
const ringHint = computed(() => {
  const card = ov.cards?.week_rate
  if (!card) return '等待 /overview'
  if (!card.available) return unavailableText(card)
  const d = card.data
  if (d.rate == null) return `${d.week_start.slice(5)} 起无任务分母`
  // `prev_rate` 是「同比上周」的唯一来源，前端不得另算（§五.3）
  return `${d.done}/${d.total} · ${d.prev_rate == null ? '上周无数据' : `上周 ${Math.round(d.prev_rate * 100)}%`}`
})
const pctCount = useCountUp(pct)

/**
 * 勉励的话语（§四.7）。
 *
 * ⚠️ 刻意**不做「换一条」按钮**：契约只下发当日一条 `{text, day, source, index, count}`，
 * 而 §四.7 写的「前端本地 `(index+1)%count` 轮换」需要**全量数组**才能转起来——拿得到下一个
 * **序号**、拿不到下一条**文本**。按钮做出来就是个假动作（刷新回同一句），已登记 TD-31。
 */
const motto = computed(() => {
  const card = ov.cards?.quote
  if (!card) return '驾驶舱已就绪，等待首屏快照'
  if (!card.available) return unavailableText(card)
  return card.data.text
})

const telemetry = computed(() => [
  {
    key: 'done',
    label: '已完成',
    value: mixKnown.value ? doneCount.value : '—',
    tone: 'success',
    raw: todayMix.value?.by_status.done ?? 0,
  },
  {
    key: 'doing',
    label: '进行中',
    value: mixKnown.value ? doingCount.value : '—',
    tone: 'primary',
    raw: todayMix.value?.by_status.doing ?? 0,
  },
  {
    key: 'todo',
    label: '待办',
    value: mixKnown.value ? todoCount.value : '—',
    tone: 'warning',
    raw: todayMix.value?.by_status.todo ?? 0,
  },
  {
    key: 'blocked',
    label: '阻塞',
    value: mixKnown.value ? blockedCount.value : '—',
    tone: 'danger',
    raw: todayMix.value?.by_status.blocked ?? 0,
  },
])

function barWidth(raw: number): string {
  // 分母 = status_counts.today.total（五态之和，服务端算），不再是 legacy stats.total
  const denom = todayMix.value?.total ?? 0
  if (!denom || !raw) return '0%'
  return `${Math.max((raw / denom) * 100, 6)}%`
}

/* ---------- /overview 首屏读数（§二.1 九卡：六张 M1 + 三张 M2 占位） ---------- */

interface Readout {
  key: OverviewCardKey
  label: string
  /** 已格式化的读数；占位格恒为 '—'，**不会是 0**（§八 验收第 4 项）。 */
  value: string
  note: string
  tone: string
  /** ok 有数 / pending 里程碑未到（D-4）/ failed 该卡取数失败 / idle 还没拉到快照 */
  state: 'ok' | 'pending' | 'failed' | 'idle'
  /** 有值时整格渲染为 RouterLink（B1：成果卡→/outcomes，引导文案不再是断头路）。 */
  to?: string
  /** 非数字读数（如 hotkey）：键帽字号而非 26px 大数字，防撑破格子。 */
  keycap?: boolean
}

/**
 * 九卡里除 `week_rate`（上环）与 `quote`（上口号）之外的七张做成读数格。
 *
 * 坏一张只灰它自己那一格（`state:'failed'`），其余照常——这就是 §三 规则 2
 * 「首屏局部降级远好于整屏 500」在 UI 上的落点；M2 三格靠 `state:'pending'` 常驻，
 * 让需求 4 的 15 项内容「看得出规划」而不是被悄悄咽掉。
 */
const readouts = computed<Readout[]>(() => {
  const cards = ov.cards
  const out: Readout[] = []

  function push<T>(
    key: OverviewCardKey,
    label: string,
    card: CardState<T> | undefined,
    tone: string,
    fmt: (data: T) => [string, string],
    to?: string,
    keycap = false,
  ): void {
    if (!card) {
      out.push({
        key,
        label,
        value: '—',
        note: '等待 /overview',
        tone: 'neutral',
        state: 'idle',
        to,
      })
      return
    }
    if (!card.available) {
      out.push({
        key,
        label,
        value: '—',
        note: unavailableText(card),
        tone: 'neutral',
        state: card.error ? 'failed' : 'pending',
        to,
      })
      return
    }
    const [value, note] = fmt(card.data)
    out.push({ key, label, value, note, tone, state: 'ok', to, keycap })
  }

  // D-5 已拍板：该数按 `work_date` 算、与 due_date 无关 → 文案写「欠账」，不写「逾期」
  push('todo_open', '今日待办', cards?.todo_open, 'warning', (d) => [
    String(d.count),
    d.overdue_count ? `含欠账 ${d.overdue_count} 条` : '无欠账',
  ])
  push('done_today', '今日完成', cards?.done_today, 'success', (d) => [
    String(d.count),
    // 「完成 N 条 + 投入 0 分钟」是契约允许的正确组合（§四.3），两者口径独立、不得互推
    `专注 ${formatDuration(d.focus_min) || '0m'}`,
  ])
  push(
    'projects',
    '进行中项目',
    cards?.projects,
    'primary',
    (d) => [
      String(d.count),
      d.items.length
        ? d.items
            .slice(0, 2)
            .map((p) => p.name)
            .join('、')
        : '暂无活跃项目',
    ],
    // B4：整格可点进只读项目页（B1 成果卡同款，引导不再是断头路）
    '/projects',
  )
  push(
    'outcomes',
    '今日成果',
    cards?.outcomes,
    'accent',
    (d) => {
      if (!d.flagged) return ['0', '去标记一条今天的工作成果 →']
      const kinds = Object.entries(d.counts)
        .filter(([, n]) => (n ?? 0) > 0)
        .map(([k, n]) => `${OUTCOME_LABELS[k as keyof typeof OUTCOME_LABELS] ?? k} ${n}`)
      // counts 求和只作读数展示，不参与任何比率计算（§五.3 禁的是另算口径）
      const sum = Object.values(d.counts).reduce((a, n) => a + (n ?? 0), 0)
      return [String(sum), kinds.join(' · ') || '今日无打标']
    },
    '/outcomes',
  )
  push('inbox', '待处理资料', cards?.inbox, 'warning', (d) => [
    String(d.count),
    d.items.length ? `最早：${d.items[0].content_short}` : '收件箱是空的',
  ], '/inbox')
  push('schedule', '今日日程', cards?.schedule, 'primary', (d) => {
    const next = [...d.items].sort((a, b) =>
      (a.start_at ?? '') < (b.start_at ?? '') ? -1 : (a.start_at ?? '') > (b.start_at ?? '') ? 1 : 0,
    )[0]
    return [
      String(d.count),
      next
        ? `${next.all_day ? '全天' : prettyTime(next.start_at ?? '')} ${next.title}`
        : '今天没有安排',
    ]
  }, '/schedule')
  // capture 卡只回 {hotkey, desktop_only}（信息管理 §四）：读数格展示快捷键入口本身
  push('capture', '快速收集', cards?.capture, 'neutral', (d) => [
    d.hotkey,
    d.desktop_only ? '桌面端全局 · 页面内可用' : '页面内快捷键',
  ], '/inbox', true)
  return out
})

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
      {
        scale: 1.14,
        duration: 0.22,
        ease: 'power2.out',
        yoyo: true,
        repeat: 1,
        clearProps: 'transform',
      },
    )
  }
}

onMounted(() => {
  ringBar.value?.setAttribute('stroke-dasharray', String(C))
  ringBar.value?.setAttribute('stroke-dashoffset', String(C * (1 - pct.value / 100)))
  // B6：feed 从 entityCache 计算，触发一次增量同步即可（refreshToday 内部调用 refreshState）
  void taskStore.refreshToday(ov.snapDate ?? todayStr())
  // /overview 是只读 GET，不进离线队列也不会自动补传，只能显式拉一次
  void ov.refresh()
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

/**
 * 写一次补一次快照。
 *
 * B6 / TD-13：todayTasks 从 entityCache 计算，写后通过 `cache.applyTask` 镜像服务端响应，
 * 列表自动反映变化，无需重 fetch。这里只需重拉 overview 聚合数（服务端权威）。
 */
function syncAfterWrite() {
  void ov.refresh()
  // 异步触发一次增量同步，拉取其他设备产生的变更（非必须，但保证最终一致性）
  void offline.refreshState()
}

function isConflict(err: unknown): boolean {
  return (err as { response?: { status?: number } })?.response?.status === 409
}

async function onSubmit(payload: LogCreatePayload) {
  saving.value = true
  try {
    const created = await createTask(
      createFromLogPayload(payload, ov.snapDate ?? todayStr()),
      crypto.randomUUID(),
    )
    // B6：镜像服务端响应入缓存，feed 立即出现新行
    await cache.applyTask(created)
    syncAfterWrite()
    if (payload.type === 'done') fireConfetti()
    toast.push('记录已保存')
  } catch (err) {
    // isQueuedError: applyOp 已在入队时乐观插入，拦截器已提示
    if (!isQueuedError(err)) toast.pushError(err, '保存失败')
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
  const id = editing.value?.id
  const t = id != null ? taskStore.todayTasks.find((x) => x.id === id) : undefined
  if (!t) return
  saving.value = true
  try {
    const patch = patchFromLogPayload(payload)
    if (isLocalRow(t)) {
      // B6：本地行编辑，改缓存 + merge 进 create op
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
    syncAfterWrite()
    toast.push('记录已更新')
    editing.value = null
  } catch (err) {
    if (isQueuedError(err)) {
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
  const t = taskStore.todayTasks.find((x) => x.id === id)
  try {
    if (t && isLocalRow(t)) {
      // B6：本地行服务端不存在，干掉队列 create 及 dependent，从缓存移除
      await offline.dropPendingCreate(t.ref_uuid!)
      await cache.dropRow(t.key)
    } else {
      await deleteTask(id, crypto.randomUUID())
      await cache.markDeleted(id)
    }
    syncAfterWrite()
    toast.push('记录已删除', 'info')
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除失败')
  }
}

/* 计时/子任务入口已恢复（B5 / §四.11）：全部走 /tasks，不收 base_version（后写者胜，
 * 无 409 路径）；写后 syncAfterWrite 补快照 + feed。B6：缓存乐观更新。
 * toast.pushError 对已入队错误自动跳过。 */
async function onTimer(log: LogEntry) {
  const t = taskStore.todayTasks.find((x) => x.id === log.id)
  if (!t) return
  const running = !!log.start_time && !log.end_time
  try {
    if (isLocalRow(t)) {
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
    } else if (running) {
      const updated = await stopTimer(log.id, crypto.randomUUID())
      await cache.applyTask(updated)
    } else {
      const updated = await startTimer(log.id, crypto.randomUUID())
      await cache.applyTask(updated)
    }
    toast.push(running ? '计时已停止，时长已计入' : '计时已开始')
    syncAfterWrite()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, running ? '停止计时失败' : '开始计时失败')
  }
}

async function onSubtaskAdd(logId: number, title: string) {
  const t = taskStore.todayTasks.find((x) => x.id === logId)
  if (t && isLocalRow(t)) {
    toast.push('子任务需联网后添加，请先同步行', 'warning')
    return
  }
  try {
    const updated = await addSubtask(logId, title, crypto.randomUUID())
    await cache.applyTask(updated)
    syncAfterWrite()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '添加子任务失败')
  }
}

async function onSubtaskToggle(logId: number, subtaskId: number, done: boolean) {
  const t = taskStore.todayTasks.find((x) => x.id === logId)
  if (t && isLocalRow(t)) {
    toast.push('子任务需联网后操作，请先同步行', 'warning')
    return
  }
  try {
    const updated = await updateSubtask(logId, subtaskId, { done }, crypto.randomUUID())
    await cache.applyTask(updated)
    syncAfterWrite()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '子任务状态更新失败')
  }
}

async function onSubtaskRemove(logId: number, subtaskId: number) {
  const t = taskStore.todayTasks.find((x) => x.id === logId)
  if (t && isLocalRow(t)) {
    toast.push('子任务需联网后操作，请先同步行', 'warning')
    return
  }
  try {
    const updated = await removeSubtask(logId, subtaskId, crypto.randomUUID())
    await cache.applyTask(updated)
    syncAfterWrite()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除子任务失败')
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
            <span ref="pctEl" class="deck-pct">
              {{ rateKnown ? pctCount : '—' }}<i v-if="rateKnown">%</i>
            </span>
            <span class="deck-pct-label">本周完成率</span>
            <span class="deck-pct-sub">{{ ringHint }}</span>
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
          <div v-if="quoteCard" class="deck-quote-meta">
            第 {{ quoteCard.index + 1 }}/{{ quoteCard.count }} 条 · {{ quoteCard.source }} ·
            {{ quoteCard.day }}
          </div>
          <!-- 遥测带：/overview status_counts.today（tasks 口径，work_date=今天，含 note、排 archived） -->
          <div
            class="tele-legend"
            title="来自 /overview status_counts.today：按 work_date=今天的五态分布，含 note、不含 archived；与下方 feed 同源（/tasks，锚点 5c 对账）"
          >
            OVERVIEW·今日分布
          </div>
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

    <!-- /overview 首屏读数：四张 M1 卡（待办/完成/项目/成果）+ 三张 M2 占位；
         week_rate 上了大环、quote 上了口号，不重复占格。坏一张只灰那一格，
         占位格显示「—」+ 里程碑，**绝不显示 0**（§二.1 / §八 验收第 4 项）。 -->
    <GlassCard :level="2" class="p-5" data-reveal>
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">首屏读数</h3>
        <span class="zone-meta">
          OVERVIEW·{{ ov.snapDate ?? '—' }}{{ ov.staleError ? ` · ${ov.staleError}` : '' }}
        </span>
      </header>
      <div class="ov-grid">
        <component
          :is="r.to ? 'RouterLink' : 'div'"
          v-for="r in readouts"
          :key="r.key"
          v-bind="r.to ? { to: r.to } : {}"
          :class="['ov-tile', `is-${r.state}`, { 'is-link': !!r.to }]"
        >
          <span class="ov-top">
            <i class="ov-dot" :style="{ background: `var(--${r.tone})` }" aria-hidden="true"></i>
            {{ r.label }}
          </span>
          <span :class="['ov-value', { 'is-keycap': r.keycap }]">{{ r.value }}</span>
          <span class="ov-note">{{ r.note || '—' }}</span>
        </component>
      </div>
    </GlassCard>

    <!-- 九轮仪表 bench：专注计量 / 同步队列灯 / 周负载 / 会话 uptime -->
    <HudGauges
      v-if="isCockpit"
      :focus-min="todayMix?.focus_min ?? null"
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
          <span class="zone-meta">
            共 {{ total ?? '—' }} 条<template v-if="taskStore.truncated">（仅载前 200）</template>
          </span>
          <span
            class="tele-legend"
            title="列表与计数走 /tasks（work_date=快照日、排 archived），与上方 OVERVIEW 读数同源对账（B3 / D-8）"
          >
            TASKS·/tasks
          </span>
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
            本周专注 {{ weekMix ? formatDuration(weekMix.focus_min) || '0m' : '—' }}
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

    <!-- 运营度量（M3-F）：自看评分卡 + 个人计数卡；自取数，不动 /overview 九卡契约 -->
    <section data-reveal>
      <GrowthMetrics />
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
