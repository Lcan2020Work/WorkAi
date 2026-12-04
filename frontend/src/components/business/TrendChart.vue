<script setup lang="ts">
/**
 * 本周趋势（ECharts 版）：平滑曲线 + 品牌渐变描边/面积 + 已完成虚线。
 * 数据源是 `week_rate.trend`（自然周，分母排 note/archived，与大环同源）；
 * TrendPoint 只有 {date,total,done}，**没有 focus_min**——tooltip 不得显示专注段。
 * 懒加载 echarts chunk；主题切换 setOption 换色；ResizeObserver 自适应。
 * 旧手绘 SVG 实现冻结在 components/legacy/TrendChartSvg.vue。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { TrendPoint } from '@/types/overview'
import { useChartTheme, withAlpha } from '@/utils/chartTheme'
import { loadECharts, type EChartsCoreOption, type EChartsType } from '@/utils/echarts'
import { getFxTier } from '@/utils/motion'

const props = defineProps<{ days: TrendPoint[] }>()

const el = ref<HTMLElement | null>(null)
const palette = useChartTheme()
let chart: EChartsType | null = null
let observer: ResizeObserver | undefined
let disposed = false

function buildOption(): EChartsCoreOption {
  const p = palette.value
  return {
    animation: getFxTier() !== 'off',
    animationDuration: 900,
    animationEasing: 'cubicOut',
    grid: { left: 34, right: 14, top: 16, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: p.glassBg3,
      borderColor: p.fieldBorder,
      textStyle: { color: p.textPrimary, fontSize: 12 },
      extraCssText:
        'backdrop-filter: blur(12px); border-radius: 12px; box-shadow: 0 12px 32px rgba(2,6,23,.35);',
      axisPointer: { lineStyle: { color: p.fieldBorder } },
      formatter: (params: unknown) => {
        const list = params as { dataIndex: number }[]
        const d = props.days[list[0]?.dataIndex ?? 0]
        return d ? `${d.date}<br/>全部 ${d.total} · 完成 ${d.done}` : ''
      },
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: props.days.map((d) => d.date.slice(5)),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: p.textMuted, fontSize: 11 },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      max: Math.max(4, ...props.days.map((d) => d.total)),
      splitLine: { lineStyle: { color: p.gridLine, type: 'dashed' } },
      axisLabel: { color: p.textMuted, fontSize: 11 },
    },
    series: [
      {
        name: '全部任务',
        type: 'line',
        smooth: true,
        symbol: 'circle',
        symbolSize: 7,
        data: props.days.map((d) => d.total),
        lineStyle: {
          width: 2.5,
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 1,
            y2: 0,
            colorStops: [
              { offset: 0, color: p.primary },
              { offset: 1, color: p.accent },
            ],
          },
          shadowColor: p.glowPrimary,
          shadowBlur: 10,
          shadowOffsetY: 4,
        },
        itemStyle: { color: p.primary, borderColor: p.bgElev, borderWidth: 2 },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: withAlpha(p.primary, 0.32) },
              { offset: 1, color: withAlpha(p.primary, 0) },
            ],
          },
        },
        emphasis: { itemStyle: { shadowBlur: 12, shadowColor: p.glowPrimary } },
      },
      {
        name: '已完成',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: props.days.map((d) => d.done),
        lineStyle: { width: 1.6, type: 'dashed', color: p.success, opacity: 0.85 },
        itemStyle: { color: p.success },
      },
    ],
  }
}

watch([() => props.days, palette], () => chart?.setOption(buildOption()))

onMounted(async () => {
  const echarts = await loadECharts()
  if (disposed || !el.value) return
  chart = echarts.init(el.value)
  chart.setOption(buildOption())
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(el.value)
})

onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div class="chart-box">
    <div ref="el" class="trend-canvas" role="img" aria-label="本周任务趋势"></div>

    <div class="chart-legend">
      <span class="flex items-center gap-2">
        <i class="legend-dot" style="background: linear-gradient(90deg, #22d3ee, #a78bfa)"></i>
        全部任务
      </span>
      <span class="flex items-center gap-2">
        <i class="legend-dot" style="background: var(--success)"></i>
        已完成
      </span>
    </div>
  </div>
</template>

<style scoped>
.trend-canvas {
  width: 100%;
  height: 210px;
}
</style>
