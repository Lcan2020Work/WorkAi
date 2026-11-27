import client from './client'
import type { ChatSource } from '@/types/chat'
import type { LogType } from '@/types/log'

export interface ChatResult {
  reply: string
  source: ChatSource
}

export function chatWithAi(query: string): Promise<ChatResult> {
  return client.post<ChatResult>('/ai/chat', { query }).then((r) => r.data)
}

export interface BriefingResult {
  content: string
  source: ChatSource
}

export function fetchBriefing(): Promise<BriefingResult> {
  return client.get<BriefingResult>('/ai/briefing').then((r) => r.data)
}

export interface SuggestResult {
  tags: string[]
  project: string
  type: LogType
  source: ChatSource
}

export function fetchSuggest(title: string, detail: string): Promise<SuggestResult> {
  return client.post<SuggestResult>('/ai/suggest', { title, detail }).then((r) => r.data)
}

export interface ReportResult {
  markdown: string
  source: ChatSource
}

export function fetchReport(range: 'day' | 'week'): Promise<ReportResult> {
  return client.post<ReportResult>('/ai/report', { range }).then((r) => r.data)
}
