/**
 * 任务类型（与 `backend/app/schemas/task.py` 对齐，M1 切读路径新建）。
 *
 * 取值清单**不是随手抄的**：`TASK_STATUSES` / `TASK_PRIORITIES` / `OUTCOME_KINDS`
 * 三个常量在 `app/db/models/work.py` 是唯一真源，后端 `task_service` 按它们校验。
 * 前端漏一个值 → 新数据来了渲染成 `undefined`；多一个值 → 编译过但后端 422。
 *
 * 时间口径（两套并存，别混）：本文件的 `completed_at` / `created_at` / `updated_at` /
 * `started_at` / `ended_at` 是**naive UTC 串**（库里直出，不带 Z），必须经 `utils/date.ts` 的 `asUtcDate` 解析
 * 后再显示——TD-29 修的就是「naive 串被当浏览器本地解析 → 少 8 小时」。
 * 而 `/overview` 的时刻字段**带显式 Z**，两种接口不能共用一个解析入口。
 */
import type { ApiEnvelope } from './api'

export type TaskStatus = 'todo' | 'doing' | 'blocked' | 'done' | 'note' | 'archived'

/** 未完结三态（对齐 `OPEN_STATUSES`）。`note` 刻意不在内：它是流水不是待办。 */
export const OPEN_STATUSES: TaskStatus[] = ['todo', 'doing', 'blocked']

export type TaskPriority = 'urgent' | 'important' | 'normal' | 'low'

/**
 * 五类成果键（对齐 `OUTCOME_KINDS`）。
 * 后端会挡非法键（`TASK_OUTCOME_KIND_INVALID`），但那是运行时 422；这里进类型是为了
 * 让「键名打错一个字母」在编译期就红——打错的后果是**永远不计数且不报错**（成果卡靠
 * `json_extract(outcome_flags, '$.<kind>')` 投影），比直接失败更难查。
 */
export type OutcomeKind = 'report' | 'material' | 'content' | 'customer' | 'experience'

export type OutcomeFlags = Partial<Record<OutcomeKind, boolean>>

export interface TaskSubtask {
  id: number
  title: string
  done: boolean
  sort_order: number
}

export interface Task {
  id: number
  title: string
  detail: string | null
  status: TaskStatus | string
  priority: TaskPriority | string
  /** 计划归属日（本地日历日）。逾期口径按它算，见 §四.2 与 D-5。 */
  work_date: string | null
  due_date: string | null
  project_id: number | null
  /** 兼容旧写法的冗余项目名，列表页直接显示这个。 */
  project: string | null
  link: string | null
  external_ref: string | null
  source: string | null
  plan_min: number
  spent_min: number
  is_key: boolean
  sort_order: number
  /** TD-30：后端 2026-12-03 才把它露进 `TaskOut`，此前被 response_model 静默丢掉。 */
  outcome_flags: OutcomeFlags | null
  tags: string[]
  subtasks: TaskSubtask[]
  /** 计时字段（B5 / TD-30 收口）：running = started_at 非空且 ended_at 空（与桥 sticky 同构）。 */
  started_at: string | null
  ended_at: string | null
  completed_at: string | null
  created_at: string | null
  updated_at: string | null
  /** 乐观锁基准：PATCH 时回填进 `base_version`，不符则 409。 */
  version: number
}

export interface TaskCreatePayload {
  title: string
  detail?: string | null
  status?: TaskStatus
  priority?: TaskPriority
  work_date?: string | null
  due_date?: string | null
  project_id?: number | null
  project?: string | null
  link?: string | null
  external_ref?: string | null
  plan_min?: number | null
  is_key?: boolean | null
  tags?: string[]
  outcome_flags?: OutcomeFlags | null
  source?: string | null
  source_ref?: string | null
  /** 前端本地 id：离线创建时用来把 outbox 里的后续操作串到同一实体（D2）。 */
  client_uuid?: string | null
}

export type TaskPatchPayload = Partial<Omit<TaskCreatePayload, 'client_uuid' | 'source_ref'>> & {
  spent_min?: number | null
  sort_order?: number | null
  /** 乐观锁：不传则服务端按当前版本放行（会丢并发保护，UI 里从列表进来的编辑必须传）。 */
  base_version?: number | null
}

export type TaskItemEnvelope = ApiEnvelope<Task>
export type TaskListEnvelope = ApiEnvelope<Task[]>
