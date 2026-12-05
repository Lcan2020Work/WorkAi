<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * 舱内仪表 bench：四格真实遥测仪表——专注计量条 / 同步队列灯 /
 * 周负载柱图 / 会话 uptime。SYNC 格可点击 = 打开同步面板。
 */
const props = defineProps<{
  /** null = 数据源不可用 → 显示「—」，**不拿 0 顶替**（§三 规则 2）。 */
  focusMin: number | null
  pending: number
  failed: number
  conflicts: number
  behind: number
  week: number[]
  /** 告警联动：有告警时四角框线转红 */
  hot?: boolean
}>()
const emit = defineEmits<{ sync: [] }>()

const FOCUS_TARGET = 120
const focusPct = computed(() => `${Math.min(100, ((props.focusMin ?? 0) / FOCUS_TARGET) * 100)}%`)

const weekMax = computed(() => Math.max(1, ...props.week))
const weekBars = computed(() => props.week.map((v) => `${Math.max(8, (v / weekMax.value) * 100)}%`))
const weekTotal = computed(() => props.week.reduce((s, v) => s + v, 0))
const queueHot = computed(() => props.pending + props.failed + props.conflicts > 0)

/* 会话 uptime：自导航上电（performance 时间原点）起跳秒，卸载清定时器 */
const uptime = ref('00:00:00')
let timer: number | undefined

function tick() {
  const s = Math.floor(performance.now() / 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  uptime.value = `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`
}

onMounted(() => {
  tick()
  timer = window.setInterval(tick, 1000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section :class="['gauges-strip', { 'is-hot': hot }]" aria-label="舱内仪表 bench">
    <div class="gauge-cell">
      <span class="gauge-head">
        <i class="gauge-dot" style="background: var(--accent)"></i>FOCUS·TODAY
      </span>
      <span class="gauge-value"
        >{{ focusMin == null ? '—' : focusMin }}<i v-if="focusMin != null">m</i></span
      >
      <span class="gauge-meter"><i :style="{ width: focusPct }"></i></span>
      <span class="gauge-sub">TARGET·{{ FOCUS_TARGET }}m</span>
    </div>

    <button
      class="gauge-cell gauge-action"
      type="button"
      title="打开同步面板"
      @click="emit('sync')"
    >
      <span class="gauge-head">
        <i
          class="gauge-dot"
          :style="{ background: queueHot ? 'var(--warning)' : 'var(--success)' }"
        ></i>
        SYNC·QUEUE
      </span>
      <span class="gauge-lamps">
        <span :class="['gauge-lamp', { hot: pending > 0 }]">P·{{ pending }}</span>
        <span :class="['gauge-lamp lamp-bad', { hot: failed > 0 }]">F·{{ failed }}</span>
        <span :class="['gauge-lamp lamp-bad', { hot: conflicts > 0 }]">C·{{ conflicts }}</span>
      </span>
      <span class="gauge-sub">LAG·{{ behind }} · 点击开面板</span>
    </button>

    <div class="gauge-cell">
      <span class="gauge-head">
        <i class="gauge-dot" style="background: var(--primary)"></i>WEEK·LOAD
      </span>
      <span class="gauge-bars">
        <i v-for="(h, i) in weekBars" :key="i" :style="{ height: h }"></i>
      </span>
      <span class="gauge-sub">7D·{{ weekTotal }} 条</span>
    </div>

    <div class="gauge-cell">
      <span class="gauge-head">
        <i class="gauge-dot" style="background: var(--success)"></i>UPTIME·SESSION
      </span>
      <span class="gauge-value gauge-mono">{{ uptime }}</span>
      <span class="gauge-sub">SINCE·POWER-ON</span>
    </div>
  </section>
</template>
