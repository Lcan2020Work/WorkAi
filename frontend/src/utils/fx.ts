/** 全局特效事件总线：confetti 礼花 / 报告弹窗 / 命令面板。 */

export const CONFETTI_EVENT = 'workai:confetti'
export const REPORT_OPEN_EVENT = 'workai:open-report'
export const PALETTE_OPEN_EVENT = 'workai:open-palette'

/** 触发一次全屏礼花（由 ConfettiHost 接收）。 */
export function fireConfetti() {
  window.dispatchEvent(new CustomEvent(CONFETTI_EVENT))
}

/** 打开 AI 报告弹窗并指定期望范围。 */
export function openReport(range: 'day' | 'week' = 'day') {
  window.dispatchEvent(new CustomEvent(REPORT_OPEN_EVENT, { detail: { range } }))
}

/** 打开命令面板（顶栏按钮触发）。 */
export function openPalette() {
  window.dispatchEvent(new CustomEvent(PALETTE_OPEN_EVENT))
}
