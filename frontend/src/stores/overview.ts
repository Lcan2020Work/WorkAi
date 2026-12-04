import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { fetchOverview } from '@/api/overview'
import type { OverviewPayload } from '@/types/overview'

/**
 * 首屏聚合数据（`/overview`）的唯一持有者，M1 切读路径新建。
 *
 * 为什么单独一个 store：与 legacy log store（读 `log_entries` 的 /stats/*）是
 * **两套口径**，混在一个 store 里必然出现「同一个名字两种算法」（`todo` 在旧接口
 * 是今日待办 2 条，在新接口是含历史欠账的 8 条），而这正是 §一 问题 3 的成因。
 * B5（D-10）：legacy log store 已全退役，本 store 是统计读数的唯一持有者。
 *
 * 失败语义是这个 store 唯一的关键设计：**刷新失败时保留上一份载荷**，不清零、
 * 不外抛。§三 规则 2 与 §八 验收第 4 项禁止把「没接上」显示成 0，所以调用方要靠
 * `staleError` 自己决定怎么说「这些数字是几点的」。
 */
export const useOverviewStore = defineStore('overview', () => {
  const payload = ref<OverviewPayload | null>(null)
  const loading = ref(false)
  /** 最近一次刷新的失败原因；成功后清空。null 且 payload 有值 = 屏上是最新快照。 */
  const staleError = ref<string | null>(null)

  const cards = computed(() => payload.value?.cards ?? null)
  /** 状态分布（§四.8 / D-7）：顶层字段不是第十张卡，信封规则与卡相同。 */
  const statusCounts = computed(() => payload.value?.status_counts ?? null)
  /** 快照基准日（服务端本地日历日）。前端一律以它为准，不用 `new Date()` 另取（§五.4）。 */
  const snapDate = computed(() => payload.value?.meta.date ?? null)
  const ready = computed(() => payload.value !== null)

  async function refresh(): Promise<void> {
    loading.value = true
    try {
      const next = await fetchOverview()
      if (next) {
        payload.value = next
        staleError.value = null
      } else {
        // 200 但载荷为空：极少见（信封拆完没了），当作失败处理而不是把屏幕清空
        staleError.value = '响应为空'
      }
    } catch (err) {
      staleError.value = err instanceof Error ? err.message : '请求失败'
    } finally {
      loading.value = false
    }
  }

  return { payload, cards, statusCounts, snapDate, ready, loading, staleError, refresh }
})
