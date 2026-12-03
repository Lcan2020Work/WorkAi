/**
 * 首屏聚合接口客户端（对齐 `app/api/v1/overview.py`，M1 切读路径新建）。
 *
 * 这个模块是「驾驶舱数字从哪来」的**唯一入口**：§八.2 三处一致性锚点成立的前提，
 * 就是卡片角标只能取自这里的 `count`，而不是 `items.length`、更不是前端另算。
 *
 * 三条会咬人的行为，写在这里而不是等组件里踩：
 * 1. **GET 不进离线队列**（`client.ts` 只排 MUTATIONS）。后端未起时本请求**直接失败**，
 *    调用方必须保留上一次数据或显式呈现离线态——**不得回落成 0**，那是把「没接上」
 *    伪装成「没有」，违反 §三 规则 2。
 * 2. **`available:false` 有两种成因**（见 types/overview.ts 的 `CardState`）：带 `reason`
 *    的是里程碑未到（设计上就该如此，D-4），带 `error` 的是这张卡本轮构建抛错。
 *    两者都要渲染占位，但文案不同，且**都不能渲染成数字 0**。
 * 3. **`meta.date` 是唯一的「今天」**。前端任何「今日/本周」判断都以它为准（§五.4），
 *    用 `new Date()` 另取一次，就会在跨日 00:00 之后出现卡片与本地文案互相矛盾。
 */
import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type { OverviewPayload } from '@/types/overview'

/** 后端默认值。首屏没有「多刷几条」的诉求——`top_n` 不是分页参数。 */
export const TOP_N_DEFAULT = 10

/**
 * 拉一次九卡快照（同一事务，卡片之间保证对得上账）。
 *
 * @param topN 只截 `items`，**不影响 `count`**——卡片角标要的是全量数。
 *   后端限 `1..50`，越界**不是截断而是 422**；前端刻意不做钳制，静默夹住只会把
 *   调用方的错误参数变成「怎么少了几条」的悬案。
 * @returns 载荷；请求成功但 `data` 为空时返回 `null`（调用方保留旧数据，不要清零）。
 */
export function fetchOverview(topN: number = TOP_N_DEFAULT): Promise<OverviewPayload | null> {
  return client
    .get<ApiEnvelope<OverviewPayload>>('/overview', { params: { top_n: topN } })
    .then((r) => r.data.data)
}
