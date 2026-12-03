/**
 * 任务接口客户端（对齐 `app/api/v1/tasks.py`，M1 切读路径新建）。
 *
 * 与旧 `api/logs.ts` 的两点差别，都是会咬人的：
 * 1. **返回带信封**：新接口是 `{data, meta}`，列表的「共 N 条」在 `meta.total`。
 *    旧 `/logs` 是裸数组。混用会静默拿到 undefined（TD-30 同一类「不报错的少字段」）。
 * 2. **时间是 naive UTC**：`completed_at` 等字段库里直出不带 Z，必须过 `asUtcDate`。
 *
 * ⚠️ 刻意**没有** `addFocus()`。后端 `POST /tasks/{id}/focus` 的 `minutes` 是 **query
 * 参数**，而离线队列 `opFromRequest`（stores/offline.ts）只在
 * ① url 字符串里带 `?minutes=` 或 ② body 里有 `minutes` 时才留得住这个值：
 * - 走 axios `params` 传 → `config.url` 不含 query → 入队后 `minutes = null`，
 *   离线记的专注时长**静默丢失**；
 * - 手拼进 url → `parseTaskPath` 的正则 `/^\/tasks(?:\/(\d+))?(?:\/(restore|focus))?\/?$/`
 *   匹配不到带 query 的路径，整条降级成 `entity:'unknown'` 走 legacy 重放。
 * 两种都能"跑通"，都不报错。等真要把专注写入切到 `/tasks` 时，先改
 * `parseTaskPath` 只解析 `url.split('?')[0]`（`minutesFrom` 本来就会自己拆 query），
 * 再补这个函数——别在没测过离线路径的情况下顺手加上。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  Task,
  TaskCreatePayload,
  TaskItemEnvelope,
  TaskListEnvelope,
  TaskPatchPayload,
} from '@/types/task'

/** 与后端 `list_tasks` 的 Query 参数一一对应（名字不能改，改了 FastAPI 静默忽略）。 */
export interface TaskQuery {
  status?: string
  priority?: string
  project_id?: number
  /** YYYY-MM-DD，精确等于。 */
  work_date?: string
  work_date_from?: string
  work_date_to?: string
  /** 仅未完结（todo/doing/blocked，含逾期）。首屏「今日待办」锚点用的就是它。 */
  open?: boolean
  /** 逗号分隔，如 `'note,archived'`。周完成率分母必须排 note（§四.5）。 */
  exclude_status?: string
  q?: string
  only_key?: boolean
  cursor?: string
  size?: number
}

/** 带 `Idempotency-Key` 时重试不会重复写（设备号由 `client.ts` 的请求拦截器统一注入）。 */
function idem(key?: string) {
  return key ? { headers: { 'Idempotency-Key': key } } : undefined
}

export function listTasks(params: TaskQuery = {}): Promise<Paged<Task>> {
  return client.get<TaskListEnvelope>('/tasks', { params }).then((r) => unwrapList(r.data))
}

export function getTask(id: number): Promise<Task | null> {
  return client.get<TaskItemEnvelope>(`/tasks/${id}`).then((r) => r.data.data)
}

export function createTask(payload: TaskCreatePayload, idemKey?: string): Promise<Task | null> {
  return client.post<TaskItemEnvelope>('/tasks', payload, idem(idemKey)).then((r) => r.data.data)
}

/**
 * PATCH 保留「显式 null」语义（后端 `exclude_unset`）：想清空 `due_date` 就传 null，
 * 不想动就别带这个键。`base_version` 从列表行带过来，不符服务端回 409。
 */
export function updateTask(
  id: number,
  patch: TaskPatchPayload,
  idemKey?: string,
): Promise<Task | null> {
  return client
    .patch<TaskItemEnvelope>(`/tasks/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

/** 软删（留墓碑）。彻底删除与恢复走 restore。 */
export function deleteTask(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/tasks/${id}`, idem(idemKey)).then((r) => r.data)
}

export function restoreTask(id: number, idemKey?: string): Promise<Task | null> {
  return client
    .post<TaskItemEnvelope>(`/tasks/${id}/restore`, null, idem(idemKey))
    .then((r) => r.data.data)
}

/**
 * 打成果标记（§四.6 的唯一写入口，D-3：只认显式标记，不自动派生）。
 * 整体覆盖 `outcome_flags`，所以调用方要传**合并后**的完整对象——后端不做增量 merge，
 * 传 `{report: true}` 会把已有的 `customer: true` 清掉。
 */
export function flagOutcome(
  id: number,
  flags: NonNullable<Task['outcome_flags']>,
  baseVersion?: number,
  idemKey?: string,
): Promise<Task | null> {
  return updateTask(id, { outcome_flags: flags, base_version: baseVersion }, idemKey)
}
