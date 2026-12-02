/**
 * ECharts 懒加载入口：图表组件共用。
 * 动态 import 让 echarts（含注册清单）独立成 chunk，不阻塞首屏关键路径。
 */
type EChartsModule = typeof import('./echartsSetup')

let loading: Promise<EChartsModule> | null = null

export function loadECharts(): Promise<EChartsModule> {
  loading ??= import('./echartsSetup')
  return loading
}

export type { EChartsCoreOption, EChartsType } from './echartsSetup'
