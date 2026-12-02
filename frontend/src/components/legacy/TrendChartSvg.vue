<script setup lang="ts">
/**
 * [已冻结] 手绘 SVG 趋势图（v0.6.0 前的实现）。
 * 已由 components/business/TrendChart.vue（ECharts 版）替代，仅存档不再引用。
 */
import { computed } from 'vue'

import type { DayStats } from '@/types/log'

const props = defineProps<{ days: DayStats[] }>()

const W = 560
const H = 210
const PAD_L = 30
const PAD_R = 14
const PAD_T = 16
const PAD_B = 30

const maxTotal = computed(() => Math.max(4, ...props.days.map((d) => d.total)))

function x(i: number): number {
  const span = (W - PAD_L - PAD_R) / Math.max(1, props.days.length - 1)
  return PAD_L + i * span
}

function y(v: number): number {
  return PAD_T + (1 - v / maxTotal.value) * (H - PAD_T - PAD_B)
}

const linePath = computed(() =>
  props.days.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(d.total).toFixed(1)}`).join(' '),
)

const donePath = computed(() =>
  props.days.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(d.done).toFixed(1)}`).join(' '),
)

const areaPath = computed(() => {
  if (!props.days.length) return ''
  const base = H - PAD_B
  return `${linePath.value} L${x(props.days.length - 1).toFixed(1)} ${base} L${x(0).toFixed(1)} ${base} Z`
})

const gridValues = computed(() => {
  const max = maxTotal.value
  return [0, Math.round(max / 2), max]
})
</script>

<template>
  <div class="chart-box">
    <svg :viewBox="`0 0 ${W} ${H}`" class="w-full" role="img" aria-label="近七日记录趋势">
      <defs>
        <linearGradient id="trend-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.34" />
          <stop offset="100%" stop-color="var(--primary)" stop-opacity="0" />
        </linearGradient>
        <linearGradient id="trend-stroke" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="#22d3ee" />
          <stop offset="100%" stop-color="#a78bfa" />
        </linearGradient>
      </defs>

      <g v-for="gv in gridValues" :key="gv">
        <line
          :x1="PAD_L"
          :x2="W - PAD_R"
          :y1="y(gv)"
          :y2="y(gv)"
          class="chart-grid"
          stroke-dasharray="3 5"
        />
        <text :x="PAD_L - 8" :y="y(gv) + 4" class="chart-axis" text-anchor="end">{{ gv }}</text>
      </g>

      <path :d="areaPath" fill="url(#trend-fill)" />
      <path
        :d="donePath"
        fill="none"
        stroke="var(--success)"
        stroke-width="1.6"
        stroke-dasharray="4 4"
        opacity="0.8"
      />
      <path
        :d="linePath"
        fill="none"
        stroke="url(#trend-stroke)"
        stroke-width="2.4"
        stroke-linecap="round"
        class="chart-line"
      />

      <g v-for="(d, i) in days" :key="d.date">
        <circle :cx="x(i)" :cy="y(d.total)" r="3.6" class="chart-dot">
          <title>
            {{ d.date }} · 共 {{ d.total }} 条 · 完成 {{ d.done }} · 专注 {{ d.focus_min }}m
          </title>
        </circle>
        <text :x="x(i)" :y="H - 10" class="chart-axis" text-anchor="middle">
          {{ d.date.slice(5) }}
        </text>
      </g>
    </svg>

    <div class="chart-legend">
      <span class="flex items-center gap-2">
        <i class="legend-dot" style="background: linear-gradient(90deg, #22d3ee, #a78bfa)"></i>
        全部记录
      </span>
      <span class="flex items-center gap-2">
        <i class="legend-dot" style="background: var(--success)"></i>
        已完成
      </span>
    </div>
  </div>
</template>
