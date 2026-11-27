import client from './client'
import type {
  LogCreatePayload,
  LogEntry,
  LogUpdatePayload,
  Subtask,
  Template,
  TemplateCreatePayload,
  TodayStats,
  WeekStats,
} from '@/types/log'

export interface LogQuery {
  date?: string
  type?: string
  project?: string
  tag?: string
  limit?: number
  offset?: number
}

export function listLogs(params?: LogQuery): Promise<LogEntry[]> {
  return client.get<LogEntry[]>('/logs', { params }).then((r) => r.data)
}

export function createLog(payload: LogCreatePayload): Promise<LogEntry> {
  return client.post<LogEntry>('/logs', payload).then((r) => r.data)
}

export function updateLog(id: number, payload: LogUpdatePayload): Promise<LogEntry> {
  return client.patch<LogEntry>(`/logs/${id}`, payload).then((r) => r.data)
}

export function deleteLog(id: number): Promise<void> {
  return client.delete(`/logs/${id}`).then((r) => r.data)
}

export function fetchTodayStats(): Promise<TodayStats> {
  return client.get<TodayStats>('/stats/today').then((r) => r.data)
}

export function fetchWeekStats(): Promise<WeekStats> {
  return client.get<WeekStats>('/stats/week').then((r) => r.data)
}

// ---------- 计时 ----------
export function startTimer(id: number): Promise<LogEntry> {
  return client.post<LogEntry>(`/logs/${id}/timer/start`).then((r) => r.data)
}

export function stopTimer(id: number): Promise<LogEntry> {
  return client.post<LogEntry>(`/logs/${id}/timer/stop`).then((r) => r.data)
}

export function addFocus(id: number, minutes: number): Promise<LogEntry> {
  return client.post<LogEntry>(`/logs/${id}/focus`, { minutes }).then((r) => r.data)
}

// ---------- 子任务 ----------
export function createSubtask(logId: number, title: string): Promise<Subtask> {
  return client.post<Subtask>(`/logs/${logId}/subtasks`, { title }).then((r) => r.data)
}

export function updateSubtask(
  id: number,
  payload: { title?: string; done?: boolean },
): Promise<Subtask> {
  return client.patch<Subtask>(`/logs/subtasks/${id}`, payload).then((r) => r.data)
}

export function deleteSubtask(id: number): Promise<void> {
  return client.delete(`/logs/subtasks/${id}`).then((r) => r.data)
}

// ---------- 重复任务模板 ----------
export function listTemplates(): Promise<Template[]> {
  return client.get<Template[]>('/templates').then((r) => r.data)
}

export function createTemplate(payload: TemplateCreatePayload): Promise<Template> {
  return client.post<Template>('/templates', payload).then((r) => r.data)
}

export function updateTemplate(
  id: number,
  payload: { active?: boolean; title?: string; recur?: 'daily' | 'weekly' },
): Promise<Template> {
  return client.patch<Template>(`/templates/${id}`, payload).then((r) => r.data)
}

export function deleteTemplate(id: number): Promise<void> {
  return client.delete(`/templates/${id}`).then((r) => r.data)
}

export function runTemplates(): Promise<{ created: number }> {
  return client.post<{ created: number }>('/templates/run').then((r) => r.data)
}
