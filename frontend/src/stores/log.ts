/**
 * legacy `log_entries` 读写 store。B3（D-8）后 LogsView 与首屏 feed 已切 `/tasks`
 * （`stores/task.ts` + `utils/taskAdapter.ts`），本 store 剩余消费点：
 * FocusTimer（专注读写同源）、模板（SettingsView/CommandPalette）、
 * CommandPalette 刷新双刷。TD-12 的 legacy 重放通道只剩这些，随 B5 全退役。
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

import * as logsApi from '@/api/logs'
import type {
  LogCreatePayload,
  LogEntry,
  LogUpdatePayload,
  Template,
  TemplateCreatePayload,
  TodayStats,
  WeekStats,
} from '@/types/log'
import type { LogType } from '@/types/log'
import { todayStr } from '@/utils/date'

export const useLogStore = defineStore('log', () => {
  const todayLogs = ref<LogEntry[]>([])
  const stats = ref<TodayStats | null>(null)
  const weekStats = ref<WeekStats | null>(null)
  const templates = ref<Template[]>([])
  const loading = ref(false)

  /** 用最新单条记录替换/插入今日列表，避免全量刷新闪烁。 */
  function upsertLog(log: LogEntry) {
    const i = todayLogs.value.findIndex((l) => l.id === log.id)
    if (i >= 0) todayLogs.value[i] = log
    else if (log.date === todayStr()) todayLogs.value.unshift(log)
  }

  async function refreshToday() {
    loading.value = true
    try {
      const [logs, todayStats] = await Promise.all([
        logsApi.listLogs({ date: todayStr(), limit: 200 }),
        logsApi.fetchTodayStats(),
      ])
      todayLogs.value = logs
      stats.value = todayStats
    } catch {
      // 离线/后端断链：保留现有数据，由离线横幅与告警条负责告知；
      // 不外抛 rejection——多处 fire-and-forget 调用点不应产生 unhandled error
    } finally {
      loading.value = false
    }
  }

  async function refreshWeek() {
    weekStats.value = await logsApi.fetchWeekStats()
  }

  async function refreshTemplates() {
    templates.value = await logsApi.listTemplates()
  }

  async function create(payload: LogCreatePayload) {
    const log = await logsApi.createLog(payload)
    await refreshToday()
    void refreshWeek().catch(() => undefined)
    return log
  }

  async function update(id: number, payload: LogUpdatePayload) {
    const log = await logsApi.updateLog(id, payload)
    upsertLog(log)
    void refreshToday()
    return log
  }

  async function remove(id: number) {
    await logsApi.deleteLog(id)
    await refreshToday()
    void refreshWeek().catch(() => undefined)
  }

  /** 看板拖拽流转状态。 */
  async function moveType(id: number, type: LogType) {
    const log = await logsApi.updateLog(id, { type })
    upsertLog(log)
    void refreshToday()
    return log
  }

  // ---------- 计时 ----------
  async function startTimer(id: number) {
    upsertLog(await logsApi.startTimer(id))
  }

  async function stopTimer(id: number) {
    const log = await logsApi.stopTimer(id)
    upsertLog(log)
    await refreshToday()
    return log
  }

  async function addFocus(id: number, minutes: number) {
    const log = await logsApi.addFocus(id, minutes)
    upsertLog(log)
    await refreshToday()
    return log
  }

  // ---------- 子任务 ----------
  async function addSubtask(logId: number, title: string) {
    await logsApi.createSubtask(logId, title)
    await refreshToday()
  }

  async function toggleSubtask(_logId: number, subtaskId: number, done: boolean) {
    await logsApi.updateSubtask(subtaskId, { done })
    await refreshToday()
  }

  async function removeSubtask(_logId: number, subtaskId: number) {
    await logsApi.deleteSubtask(subtaskId)
    await refreshToday()
  }

  // ---------- 模板 ----------
  async function addTemplate(payload: TemplateCreatePayload) {
    await logsApi.createTemplate(payload)
    await refreshTemplates()
  }

  async function setTemplateActive(id: number, active: boolean) {
    await logsApi.updateTemplate(id, { active })
    await refreshTemplates()
  }

  async function removeTemplate(id: number) {
    await logsApi.deleteTemplate(id)
    await refreshTemplates()
  }

  async function runTemplates() {
    const result = await logsApi.runTemplates()
    await refreshToday()
    return result.created
  }

  return {
    todayLogs,
    stats,
    weekStats,
    templates,
    loading,
    refreshToday,
    refreshWeek,
    refreshTemplates,
    create,
    update,
    remove,
    moveType,
    startTimer,
    stopTimer,
    addFocus,
    addSubtask,
    toggleSubtask,
    removeSubtask,
    addTemplate,
    setTemplateActive,
    removeTemplate,
    runTemplates,
  }
})
