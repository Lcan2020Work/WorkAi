/**
 * 今日任务列表（B3，工作中心 §四.9 / D-8）——首屏 feed 的 tasks 口径数据源。
 *
 * 与 legacy 的分工（B5 / D-10 后）：legacy log store 已退役，本 store 是今日 feed
 * 与 FocusTimer 候选列表的唯一数据源；模板链路仍走 /templates（物化留双写桥）。
 * 写操作（create/update/delete/计时/子任务）由调用点直接走 `api/tasks.ts`（带
 * Idempotency-Key，PATCH 带 base_version），写完 `refreshToday()` + `ov.refresh()`
 * ——写一次补一次快照。
 *
 * 「共 N 条」用 `todayTotal`（meta.total，全量过滤后总数），不是 items.length：
 * 它与 /overview `status_counts.today.total` 同参数（work_date + 排 archived），
 * 对账成立（锚点 5c）。单页 size=200 是后端上限，超出时 truncated=true，
 * UI 诚实标「200+」不装全量。
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

import { listTasks } from '@/api/tasks'
import type { Task } from '@/types/task'
import { todayStr } from '@/utils/date'

export const useTaskStore = defineStore('task', () => {
  const todayTasks = ref<Task[]>([])
  const todayTotal = ref<number | null>(null)
  const truncated = ref(false)
  const loading = ref(false)

  /** date 缺省用浏览器今天；Dashboard 传 ov.snapDate（§五.4 快照基准日优先）。 */
  async function refreshToday(date?: string) {
    loading.value = true
    try {
      const page = await listTasks({
        work_date: date ?? todayStr(),
        exclude_status: 'archived',
        size: 200,
      })
      todayTasks.value = page.items
      todayTotal.value = page.total
      truncated.value = page.total > page.items.length
    } catch {
      // 离线/后端断链：保留现有数据，由离线横幅与告警条负责告知；
      // 不外抛 rejection——多处 fire-and-forget 调用点不应产生 unhandled error
    } finally {
      loading.value = false
    }
  }

  return { todayTasks, todayTotal, truncated, loading, refreshToday }
})