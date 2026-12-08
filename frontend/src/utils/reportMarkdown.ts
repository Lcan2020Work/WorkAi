import type { ReportKind } from '@/api/reports'

/**
 * 报告导出（M3-C）：文件名与 .md 下载。
 *
 * 文件名带周期起点而不是「今天」：同一份周报任何时候导出都应指向它覆盖的那一周，
 * 否则历史报告导出后无法从文件名区分（与 reviews 的 period_start 口径一致）。
 */
const KIND_SLUG: Record<ReportKind, string> = {
  day: 'daily',
  week: 'weekly',
  month: 'monthly',
}

export function reportFileName(kind: ReportKind, periodStart: string): string {
  return `workai-${KIND_SLUG[kind]}-report-${periodStart}.md`
}

/** 触发浏览器下载 .md 文件（Blob + objectURL，不引外部依赖）。 */
export function downloadMarkdown(fileName: string, text: string): void {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = fileName
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}