/** HUD 系统灯条段：驾驶舱遥测/告警语义，跨总览/同步面板/AI 会话共用。 */
export interface HudSegment {
  key: string
  label: string
  /** 语义色：ok 绿 / warn 琥珀 / bad 玫瑰；缺省为中性读数 */
  tone?: 'ok' | 'warn' | 'bad'
  /** 告警 beacon：呼吸闪烁（off/reduced-motion 自动静止） */
  beacon?: boolean
  /** 可点击操控：点击触发 select 事件 */
  action?: boolean
  title?: string
}

/** 示波镜 blip：方位由组件按序号均布，尺寸随 count 增长 */
export interface ScopeItem {
  key: string
  label: string
  tone: 'success' | 'primary' | 'warning' | 'danger' | 'neutral'
  count: number
}
