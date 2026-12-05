/**
 * 今日任务列表（B3，工作中心 §四.9 / D-8）——首屏 feed 的 tasks 口径数据源。
 *
 * 与 legacy 的分工（B5 / D-10 后）：legacy log store 已退役，本 store 是今日 feed
 * 与 FocusTimer 候选列表的唯一数据源；模板链路仍走 /templates（物化留双写桥）。
 *
 * B6 / TD-13 改造：`todayTasks` 改从 `entityCache` 计算（不再直接调 `listTasks`），
 * 离线新建行立即可见于首屏；`refreshToday` 不再 fetch 列表，而是触发一次增量同步。
 * 「共 N 条」由缓存行数给出（全量基线，不受单页 200 限制），`truncated` 恒为 false。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { useEntityCacheStore } from '@/stores/entityCache'
import { todayStr } from '@/utils/date'

export const useTaskStore = defineStore('task', () => {
  const cache = useEntityCacheStore()
  /** 当前查询日期；undefined 则每次取 todayStr()。 */
  const queryDate = ref<string | undefined>(undefined)

  /** B6：读源改 entityCache.query()，全量可见（含本地新建乐观行）。 */
  const todayTasks = computed(() =>
    cache.query({ date: queryDate.value ?? todayStr(), excludeStatus: ['archived'] }),
  )
  const todayTotal = computed<number | null>(() =>
    cache.hydrated ? todayTasks.value.length : null,
  )
  /** entityCache 是全量基线，不存在单页截断。 */
  const truncated = computed(() => false)
  /** 首次 hydrate 未完成前骨架可见。 */
  const loading = computed(() => !cache.hydrated)

  /**
   * 触发一次增量同步（B6 起不再直接 fetch 列表）。
   * DashboardView 的 syncAfterWrite 调用这个方法以拉最新服务端状态。
   * 动态 import 避免 store 定义时的潜在循环引用。
   */
  async function refreshToday(date?: string) {
    if (date !== undefined) queryDate.value = date
    const { useOfflineStore } = await import('@/stores/offline')
    await useOfflineStore().refreshState()
  }

  return { todayTasks, todayTotal, truncated, loading, refreshToday }
})
