/**
 * 任务接口客户端（对齐 `app/api/v1/tasks.py`，M1 切读路径新建）。
 *
 * 与旧 `api/logs.ts` 的两点差别，都是会咬人的：
 * 1. **返回带信封**：新接口是 `{data, meta}`，列表的「共 N 条」在 `meta.total`。
 *    旧 `/logs` 是裸数组。混用会静默拿到 undefined（TD-30 同一类「不报错的少字段」）。
 * 2. **时间是 naive UTC**：`completed_at` 等字段库里直出不带 Z，必须过 `asUtcDate`。
 *
 * ⚠️ `addFocus()` 的离线陷阱（B5 已处理，改这里前先读）：后端 `POST /tasks/{id}/focus`
 * 的 `minutes` 是 **query 参数**，而离线队列 `opFromRequest`（stores/offline.ts）只在
 * ① url 字符串里带 `?minutes=` 或 ② body 里有 `minutes` 时才留得住这个值：
 * - 走 axios `params` 传 → `config.url` 不含 query → 入队后 `minutes = null`，
 *   离线记的专注时长**静默丢失**——所以下面是手拼进 url，不是 `params`；
 * - `parseTaskPath` 已先拆 `url.split('?')[0]` 再匹配（B5），带 query 的路径不会
 *   降级成 `entity:'unknown'` 走 legacy 重放。两条都验过离线路径才准动。
 *
 * 计时/子任务（B5 / §四.11 / D-9）：timer start/stop 与 subtasks CRUD 均已协议化
 * （sync 五新 op）；计时在线请求不带 `at`（用服务器时刻），离线入队时由
 * `opFromRequest` 捕获客户端当前时刻，重放不用服务器时间。都不收 base_version。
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

/**
 * 专注工时（B5 切自 legacy /logs）。`minutes` 手拼进 url 而非 axios `params`：
 * 拦截器入队只读 `config.url`，params 不在里面 → 离线时长会静默丢（见文件头）。
 */
export function addFocus(id: number, minutes: number, idemKey?: string): Promise<Task | null> {
  return client
    .post<TaskItemEnvelope>(`/tasks/${id}/focus?minutes=${minutes}`, null, idem(idemKey))
    .then((r) => r.data.data)
}

/** 开始计时：计时中再 start 是幂等 no-op（后端不重置起始）；不带 at，离线入队时捕获。 */
export function startTimer(id: number, idemKey?: string): Promise<Task | null> {
  return client
    .post<TaskItemEnvelope>(`/tasks/${id}/timer/start`, null, idem(idemKey))
    .then((r) => r.data.data)
}

/** 停止计时：未在计时 → 422 TASK_TIMER_NOT_RUNNING；时长 max(1, round)（TD-29 同式）。 */
export function stopTimer(id: number, idemKey?: string): Promise<Task | null> {
  return client
    .post<TaskItemEnvelope>(`/tasks/${id}/timer/stop`, null, idem(idemKey))
    .then((r) => r.data.data)
}

/** 新建子任务（201）：空标题 → 422 SUBTASK_TITLE_REQUIRED；返回整条任务信封。 */
export function addSubtask(id: number, title: string, idemKey?: string): Promise<Task | null> {
  return client
    .post<TaskItemEnvelope>(`/tasks/${id}/subtasks`, { title }, idem(idemKey))
    .then((r) => r.data.data)
}

/** 子任务部分更新（title?/done?）；不存在 → 404 SUBTASK_NOT_FOUND。 */
export function updateSubtask(
  id: number,
  subtaskId: number,
  patch: { title?: string; done?: boolean },
  idemKey?: string,
): Promise<Task | null> {
  return client
    .patch<TaskItemEnvelope>(`/tasks/${id}/subtasks/${subtaskId}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

/** 硬删子任务（无软删列），返回整条任务信封。 */
export function removeSubtask(
  id: number,
  subtaskId: number,
  idemKey?: string,
): Promise<Task | null> {
  return client
    .delete<TaskItemEnvelope>(`/tasks/${id}/subtasks/${subtaskId}`, idem(idemKey))
    .then((r) => r.data.data)
}
