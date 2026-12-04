import type { LogType, Priority } from '@/types/log'
import { todayStr } from '@/utils/date'

export interface LogTypeMeta {
  label: string
  icon: string
  tone: 'emerald' | 'cyan' | 'amber' | 'rose' | 'slate'
}

/** 五态语义映射：done=emerald / doing=cyan / todo=amber / blocked=rose / note=slate */
export const LOG_TYPE_META: Record<LogType, LogTypeMeta> = {
  done: { label: '已完成', icon: '✓', tone: 'emerald' },
  doing: { label: '进行中', icon: '◐', tone: 'cyan' },
  todo: { label: '待办', icon: '○', tone: 'amber' },
  blocked: { label: '阻塞', icon: '!', tone: 'rose' },
  note: { label: '备注', icon: '✎', tone: 'slate' },
}

export interface PriorityMeta {
  label: string
  icon: string
  tone: 'rose' | 'amber' | 'slate'
}

/** 优先级语义映射：urgent=rose / important=amber / normal=slate */
export const PRIORITY_META: Record<Priority, PriorityMeta> = {
  urgent: { label: '紧急', icon: '⚡', tone: 'rose' },
  important: { label: '重要', icon: '★', tone: 'amber' },
  normal: { label: '普通', icon: '·', tone: 'slate' },
}

/** 分钟数格式化：90 → 1h 30m */
export function formatDuration(minutes: number): string {
  if (!minutes || minutes <= 0) return ''
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h && m) return `${h}h ${m}m`
  if (h) return `${h}h`
  return `${m}m`
}

/**
 * 未完成且截止日早于今天 → 「已过截止」（第三套尺，D-6 边界，B2 改名）。
 * 纯 `due_date`、无 `work_date` 兜底——与待办卡「欠账」（work_date<today）、
 * 项目卡「超期未交付」（COALESCE(due_date,work_date)<today）是三把不同的尺：
 * 谓词不动、只改文案，三名各自成立，禁止互相对账。
 */
export function isOverdue(log: { due_date: string | null; type: LogType | string }): boolean {
  if (!log.due_date || log.type === 'done') return false
  return log.due_date < todayStr()
}
