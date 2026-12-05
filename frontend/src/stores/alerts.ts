import { defineStore } from 'pinia'

/** 单条告警历史：raised = 告警出现，cleared = 告警解除。 */
export interface AlertHistoryEntry {
  id: string
  ts: number
  key: string
  label: string
  change: 'raised' | 'cleared'
}

const HISTORY_KEY = 'workai:alert-history'
const MAX_ENTRIES = 50

type AlertChange = Omit<AlertHistoryEntry, 'id' | 'ts'>

function isEntry(v: unknown): v is AlertHistoryEntry {
  if (!v || typeof v !== 'object') return false
  const e = v as Record<string, unknown>
  return (
    typeof e.id === 'string' &&
    typeof e.ts === 'number' &&
    typeof e.key === 'string' &&
    typeof e.label === 'string' &&
    (e.change === 'raised' || e.change === 'cleared')
  )
}

function load(): AlertHistoryEntry[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY)
    if (!raw) return []
    const arr: unknown = JSON.parse(raw)
    return Array.isArray(arr) ? arr.filter(isEntry).slice(0, MAX_ENTRIES) : []
  } catch {
    return []
  }
}

/**
 * MASTER·CAUTION 告警历史（本机持久化，最近 50 条，跨刷新可回放）。
 * raised/cleared 成对记录；历史面板逐条回放（alert 音 + 预览灯条）。
 */
export const useAlertHistoryStore = defineStore('alertHistory', {
  state: () => ({ entries: load() }),
  actions: {
    record(entry: AlertChange) {
      const full: AlertHistoryEntry = {
        ...entry,
        id: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
        ts: Date.now(),
      }
      this.entries = [full, ...this.entries].slice(0, MAX_ENTRIES)
      localStorage.setItem(HISTORY_KEY, JSON.stringify(this.entries))
    },
    clear() {
      this.entries = []
      localStorage.removeItem(HISTORY_KEY)
    },
  },
})
