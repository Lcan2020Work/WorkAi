/**
 * 新规范接口的统一信封（对齐 `app/schemas/common.py` 的 `ApiResponse` / `PageMeta`）。
 *
 * 为什么要单独一个文件而不是各模块各写一份：旧 `/logs` 一族返回**裸 JSON**
 * （看 `api/logs.ts`，一律 `.then((r) => r.data)`），新接口一律多包一层。切读路径
 * 时最容易出现「有的拆一层有的拆两层」，字段静默变 undefined 且不报错——TD-30
 * 那个 `response_model` 过滤坑就是同一类「不报错的少字段」。
 *
 * `meta.total` 不是可选装饰：[工作中心.md §八.2](../../../docs/30-PRODUCT/工作中心.md)
 * 的三处一致性锚点，断言的就是「首屏卡片 count == 明细接口 `meta.total`」。前端若
 * 拿 `items.length` 当总数，翻页场景下必然与角标不一致（TD-25 同族错误）。
 */
export interface PageMeta {
  /** 全量条数（不受分页影响）；单对象接口为 null。 */
  total?: number | null
  next_cursor?: string | null
  page_size?: number
  server_time?: string | null
}

export interface ApiEnvelope<T> {
  data: T | null
  meta?: PageMeta | null
}

/** 列表接口拆成 `{ items, meta }`，让「总数」显式出现在调用点而不是被丢掉。 */
export interface Paged<T> {
  items: T[]
  total: number
  nextCursor: string | null
}

export function unwrapList<T>(envelope: ApiEnvelope<T[]> | undefined): Paged<T> {
  const items = envelope?.data ?? []
  return {
    items,
    // `meta.total` 缺失才退回条数：此时「总数」只覆盖了当前页，不能当成全量用
    total: envelope?.meta?.total ?? items.length,
    nextCursor: envelope?.meta?.next_cursor ?? null,
  }
}
