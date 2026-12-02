/**
 * ECharts 注册清单：静态具名导入保证 tree-shaking，
 * 本模块整体被 utils/echarts.ts 动态加载，独立成 chunk。
 */
import { use } from 'echarts/core'
import { LineChart, PieChart } from 'echarts/charts'
import { GridComponent, TitleComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([LineChart, PieChart, GridComponent, TooltipComponent, TitleComponent, CanvasRenderer])

export { init } from 'echarts/core'
export type { EChartsType, EChartsCoreOption } from 'echarts/core'
