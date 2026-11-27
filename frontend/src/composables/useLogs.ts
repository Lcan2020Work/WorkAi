import { storeToRefs } from 'pinia'

import { useLogStore } from '@/stores/log'

/** 今日工作流的读写入口：记录 / 统计 / 周趋势 / 计时 / 子任务 / 模板。 */
export function useLogs() {
  const store = useLogStore()
  const { todayLogs, stats, weekStats, templates, loading } = storeToRefs(store)
  return {
    todayLogs,
    stats,
    weekStats,
    templates,
    loading,
    refresh: store.refreshToday,
    refreshWeek: store.refreshWeek,
    refreshTemplates: store.refreshTemplates,
    create: store.create,
    update: store.update,
    remove: store.remove,
    moveType: store.moveType,
    startTimer: store.startTimer,
    stopTimer: store.stopTimer,
    addFocus: store.addFocus,
    addSubtask: store.addSubtask,
    toggleSubtask: store.toggleSubtask,
    removeSubtask: store.removeSubtask,
    addTemplate: store.addTemplate,
    setTemplateActive: store.setTemplateActive,
    removeTemplate: store.removeTemplate,
    runTemplates: store.runTemplates,
  }
}
