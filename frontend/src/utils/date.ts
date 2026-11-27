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

/** 仅取时间部分 HH:mm */
export function prettyTime(created_at: string): string {
  const d = new Date(created_at.replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return created_at
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
