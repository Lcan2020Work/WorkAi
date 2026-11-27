/** 工作记录相关类型，与后端 schemas/log.py 对齐。 */
export type LogType = 'done' | 'doing' | 'todo' | 'blocked' | 'note'

export type Priority = 'urgent' | 'important' | 'normal'

export type Recur = 'daily' | 'weekly'

export interface Subtask {
  id: number
  log_id: number
  title: string
  done: number
  created_at: string
}

export interface LogEntry {
  id: number
  date: string
  project: string
  title: string
  detail: string
  type: LogType
  priority: Priority | string
  created_at: string
  start_time: string | null
  end_time: string | null
  duration_min: number
  due_date: string | null
  link: string | null
  tags: string[]
  subtasks: Subtask[]
  source_template_id: number | null
}

export interface LogCreatePayload {
  title: string
  type: LogType
  detail: string
  project: string
  priority: Priority
  due_date: string
  link: string
  tags: string[]
}

export interface LogUpdatePayload {
  title?: string
  type?: LogType
  detail?: string
  project?: string
  priority?: Priority
  due_date?: string
  link?: string
  tags?: string[]
}

export interface TodayStats {
  total: number
  by_type: Record<LogType, number>
  focus_min: number
}

export interface DayStats {
  date: string
  total: number
  done: number
  focus_min: number
}

export interface WeekStats {
  days: DayStats[]
  by_type: Record<LogType, number>
  focus_total: number
}

export interface Template {
  id: number
  title: string
  type: LogType | string
  project: string
  priority: Priority | string
  recur: Recur
  weekday: number | null
  active: number
  created_at: string
}

export interface TemplateCreatePayload {
  title: string
  recur: Recur
  type?: LogType
  project?: string
  priority?: Priority
  weekday?: number | null
}

export const LOG_TYPES: LogType[] = ['done', 'doing', 'todo', 'blocked', 'note']

export const PRIORITIES: Priority[] = ['urgent', 'important', 'normal']
