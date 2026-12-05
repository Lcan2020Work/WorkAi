<script setup lang="ts">
/**
 * 状态分布（ECharts 版）：环形分段展开动画 + hover 扇区外扩 + 中心总数。
 * 颜色读取主题色板，右侧 HTML 图例保留；空数据渲染灰色占位环。
 * 旧手绘 SVG 实现冻结在 components/legacy/TypeDonutSvg.vue。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { LogType } from '@/types/log'
import { useChartTheme } from '@/utils/chartTheme'
import { loadECharts, type EChartsCoreOption, type EChartsType } from '@/utils/echarts'
import { LOG_TYPE_META } from '@/utils/logMeta'
import { getFxTier } from '@/utils/motion'

const props = defineProps<{ byType: Record<LogType, number> }>()

const el = ref<HTMLElement | null>(null)
const palette = useChartTheme()
let chart: EChartsType | null = null
let observer: ResizeObserver | undefined
let disposed = false

const colors = computed<Record<LogType, string>>(() => ({
  done: palette.value.success,
  doing: palette.value.primary,
  todo: palette.value.warning,
  blocked: palette.value.danger,
  note: palette.value.neutral,
}))

const total = computed(() =>
  (Object.keys(props.byType) as LogType[]).reduce((sum, t) => sum + (props.byType[t] ?? 0), 0),
)

function buildOption(): EChartsCoreOption {
  const p = palette.value
  const data = total.value
    ? (Object.keys(LOG_TYPE_META) as LogType[])
        .filter((t) => (props.byType[t] ?? 0) > 0)
        .map((t) => ({
          name: LOG_TYPE_META[t].label,
          value: props.byType[t],
          itemStyle: { color: colors.value[t] },
        }))
    : [
        {
          name: '',
          value: 1,
          itemStyle: { color: p.fieldBorder },
          emphasis: { disabled: true },
          tooltip: { show: false },
        },
      ]
  return {
    animation: getFxTier() !== 'off',
    animationDuration: 900,
    animationEasing: 'cubicOut',
    tooltip: {
      trigger: 'item',
      backgroundColor: p.glassBg3,
      borderColor: p.fieldBorder,
      textStyle: { color: p.textPrimary, fontSize: 12 },
      extraCssText:
        'backdrop-filter: blur(12px); border-radius: 12px; box-shadow: 0 12px 32px rgba(2,6,23,.35);',
      formatter: '{b}：{c} 条（{d}%）',
    },
    title: {
      text: String(total.value),
      subtext: '本周记录',
      left: 'center',
      top: '34%',
      itemGap: 4,
      textStyle: { color: p.textPrimary, fontSize: 24, fontWeight: 700 },
      subtextStyle: { color: p.textMuted, fontSize: 11 },
    },
    series: [
      {
        type: 'pie',
        radius: ['64%', '84%'],
        center: ['50%', '50%'],
        label: { show: false },
        labelLine: { show: false },
        itemStyle: { borderColor: p.bgElev, borderWidth: 2, borderRadius: 6 },
        emphasis: {
          scale: true,
          scaleSize: 5,
          itemStyle: { shadowBlur: 16, shadowColor: p.glowPrimary },
        },
        animationType: 'expansion',
        data,
      },
    ],
  }
}

watch([() => props.byType, palette], () => chart?.setOption(buildOption()), { deep: true })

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
  <div class="flex items-center gap-6">
    <div ref="el" class="donut-canvas" role="img" aria-label="状态分布"></div>

    <div class="flex min-w-0 flex-1 flex-col gap-2">
      <div
        v-for="t in Object.keys(LOG_TYPE_META) as LogType[]"
        :key="t"
        class="flex items-center gap-2 text-[13px]"
      >
        <i class="legend-dot" :style="{ background: colors[t] }"></i>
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

<style scoped>
.donut-canvas {
  width: 140px;
  height: 140px;
  flex-shrink: 0;
}
</style>
