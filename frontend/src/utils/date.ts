/** 本地时区的 YYYY-MM-DD，与后端 date.today() 口径一致。 */
export function todayStr(): string {
  const d = new Date()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${m}-${day}`
}

/** 中文日期文案，如 11月27日 周五 */
export function prettyDate(dateStr: string): string {
  const d = new Date(`${dateStr}T00:00:00`)
  if (Number.isNaN(d.getTime())) return dateStr
  const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()]
  return `${d.getMonth() + 1}月${d.getDate()}日 ${week}`
}

/** 后端时间戳一律 UTC naive（ADR-011）：补 Z 按 UTC 解析，再转浏览器本地时区显示。
 * 原来直接 new Date(naive 串) 被当本地时刻，UTC 的 created_at 显示慢 8 小时（TD-29 同族）。 */
function asUtcDate(value: string): Date {
  const iso = value.replace(' ', 'T')
  return new Date(/(Z|[+-]\d{2}:?\d{2})$/.test(iso) ? iso : `${iso}Z`)
}

/** 仅取时间部分 HH:mm（本地时区） */
export function prettyTime(created_at: string): string {
  const d = asUtcDate(created_at)
  if (Number.isNaN(d.getTime())) return created_at
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** MM-DD HH:mm（本地时区）：自动化的 last_run_at / 运行历史时间 */
export function prettyDateTime(value: string): string {
  const d = asUtcDate(value)
  if (Number.isNaN(d.getTime())) return value
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${mm}-${dd} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
