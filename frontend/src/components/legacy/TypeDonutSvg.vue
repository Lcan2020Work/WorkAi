<script setup lang="ts">
/**
 * [已冻结] 手绘 SVG 状态分布环形图（v0.6.0 前的实现）。
 * 已由 components/business/TypeDonut.vue（ECharts 版）替代，仅存档不再引用。
 */
import { computed } from 'vue'

import type { LogType } from '@/types/log'
import { LOG_TYPE_META } from '@/utils/logMeta'

const props = defineProps<{ byType: Record<LogType, number> }>()

const COLORS: Record<LogType, string> = {
  done: '#34d399',
  doing: '#22d3ee',
  todo: '#fbbf24',
  blocked: '#fb7185',
  note: '#94a3b8',
}

const R = 54
const C = 2 * Math.PI * R

const total = computed(() =>
  (Object.keys(props.byType) as LogType[]).reduce((sum, t) => sum + (props.byType[t] ?? 0), 0),
)

const segments = computed(() => {
  let acc = 0
  return (Object.keys(LOG_TYPE_META) as LogType[])
    .filter((t) => (props.byType[t] ?? 0) > 0)
    .map((t) => {
      const value = props.byType[t]
      const frac = value / total.value
      const seg = { type: t, value, frac, offset: acc }
      acc += frac
      return seg
    })
})
</script>

<template>
  <div class="flex items-center gap-6">
    <svg viewBox="0 0 140 140" class="donut-svg" role="img" aria-label="状态分布">
      <circle cx="70" cy="70" :r="R" class="donut-track" />
      <g transform="rotate(-90 70 70)">
        <circle
          v-for="s in segments"
          :key="s.type"
          cx="70"
          cy="70"
          :r="R"
          fill="none"
          :stroke="COLORS[s.type]"
          stroke-width="16"
          :stroke-dasharray="`${s.frac * C} ${C}`"
          :stroke-dashoffset="`${-s.offset * C}`"
          class="donut-seg"
        >
          <title>{{ LOG_TYPE_META[s.type].label }} {{ s.value }} 条</title>
        </circle>
      </g>
      <text x="70" y="66" text-anchor="middle" class="donut-value">{{ total }}</text>
      <text x="70" y="84" text-anchor="middle" class="donut-caption">本周记录</text>
    </svg>

    <div class="flex min-w-0 flex-1 flex-col gap-2">
      <div
        v-for="t in Object.keys(LOG_TYPE_META) as LogType[]"
        :key="t"
        class="flex items-center gap-2 text-[13px]"
      >
        <i class="legend-dot" :style="{ background: COLORS[t] }"></i>
        <span class="flex-1 truncate donut-legend-label">{{ LOG_TYPE_META[t].label }}</span>
        <span class="font-semibold stat-value-inline">{{ byType[t] ?? 0 }}</span>
        <span class="donut-pct"
          >{{ total ? Math.round(((byType[t] ?? 0) / total) * 100) : 0 }}%</span
        >
      </div>
      <div v-if="!total" class="text-xs donut-legend-label">本周暂无记录</div>
    </div>
  </div>
</template>
