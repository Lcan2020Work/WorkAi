/**
 * 图表/粒子共用主题色板：从 Design Tokens（CSS 变量）读取当前主题颜色，
 * 监听 html[data-theme] 变化，暗色/亮色切换时图表与 three.js 同步换色。
 */
import { onScopeDispose, ref, type Ref } from 'vue'

export interface ChartPalette {
  primary: string
  primaryStrong: string
  accent: string
  success: string
  warning: string
  danger: string
  neutral: string
  textPrimary: string
  textSecondary: string
  textMuted: string
  gridLine: string
  fieldBorder: string
  bgBase: string
  bgElev: string
  glassBg3: string
  glowPrimary: string
  isDark: boolean
  /** 驾驶舱告警态（html[data-alert='1']）：地平线等舱内视觉转 danger 红 */
  alert: boolean
}

function cssVar(styles: CSSStyleDeclaration, name: string): string {
  return styles.getPropertyValue(name).trim()
}

/** #rrggbb 转 rgba，供 ECharts 渐变面积等需要透明度的场景使用。 */
export function withAlpha(color: string, alpha: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color)
  if (!m) return color
  const n = parseInt(m[1], 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}

export function readChartPalette(): ChartPalette {
  const styles = getComputedStyle(document.documentElement)
  return {
    primary: cssVar(styles, '--primary'),
    primaryStrong: cssVar(styles, '--primary-strong'),
    accent: cssVar(styles, '--accent'),
    success: cssVar(styles, '--success'),
    warning: cssVar(styles, '--warning'),
    danger: cssVar(styles, '--danger'),
    neutral: cssVar(styles, '--neutral'),
    textPrimary: cssVar(styles, '--text-primary'),
    textSecondary: cssVar(styles, '--text-secondary'),
    textMuted: cssVar(styles, '--text-muted'),
    gridLine: cssVar(styles, '--grid-line'),
    fieldBorder: cssVar(styles, '--field-border'),
    bgBase: cssVar(styles, '--bg-base'),
    bgElev: cssVar(styles, '--bg-elev'),
    glassBg3: cssVar(styles, '--glass-bg-3'),
    glowPrimary: cssVar(styles, '--glow-primary'),
    isDark: document.documentElement.dataset.theme !== 'light',
    alert: document.documentElement.dataset.alert === '1',
  }
}

/** 响应式色板：主题切换自动更新，作用域销毁时断开监听。 */
export function useChartTheme(): Ref<ChartPalette> {
  const palette = ref(readChartPalette())
  const observer = new MutationObserver(() => {
    palette.value = readChartPalette()
  })
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme', 'data-alert'],
  })
  onScopeDispose(() => observer.disconnect())
  return palette
}
