/** 全局特效事件总线：confetti 礼花 / 报告弹窗 / 命令面板 / 同步面板。 */

export const CONFETTI_EVENT = 'workai:confetti'
export const REPORT_OPEN_EVENT = 'workai:open-report'
export const PALETTE_OPEN_EVENT = 'workai:open-palette'
export const SYNC_OPEN_EVENT = 'workai:open-sync'
export const KEYMAP_OPEN_EVENT = 'workai:open-keymap'
export const ALERT_LOG_EVENT = 'workai:open-alert-log'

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

/** 打开同步面板：离线队列、失败与冲突都在这里看得见、处理得掉。 */
export function openSyncPanel() {
  window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
}

/** 打开驾驶舱键盘操控表（H / ? 键或灯条 KEYS 段触发）。 */
export function openKeymap() {
  window.dispatchEvent(new CustomEvent(KEYMAP_OPEN_EVENT))
}

/** 打开告警历史回放面板（L 键或 MASTER·CAUTION 条 LOG 芯片触发）。 */
export function openAlertLog() {
  window.dispatchEvent(new CustomEvent(ALERT_LOG_EVENT))
}
