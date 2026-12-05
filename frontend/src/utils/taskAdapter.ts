/**
 * Task → LogEntry 视图模型适配层（B3，工作中心 §四.9 / D-8）。
 *
 * 为什么适配而不是重写子组件：LogCard/KanbanBoard/TimelineList/LogForm 都消费
 * LogEntry，重写四个组件会把「读切批次」变成「UI 重构批次」，红灯面不好归因。
 *
 * ⚠️ 两条会咬人的边界：
 * 1. **适配产物的 id 是 task id**（`log_entries.id ≠ tasks.id`，双写桥是两条实体）。
 *    拿它打 legacy `/logs` 写接口会命中错误实体——写操作一律走 `/tasks`。
 * 2. `start_time/end_time` 自 B5 起真映射 `started_at/ended_at`（TD-30 收口，
 *    TaskOut 已露出）；计时中 = start_time 非空且 end_time 空（与桥 sticky 同构）。
 *    子任务增/勾/删走 `/tasks/{id}/subtasks*`（§四.11），LogCard 两开关已移除。
 */
import type { LogCreatePayload, LogEntry, LogType } from '@/types/log'
import type { Task, TaskCreatePayload, TaskPatchPayload } from '@/types/task'

export function taskToLogEntry(t: Task): LogEntry {
  return {
    id: t.id,
    date: t.work_date ?? '',
    project: t.project ?? '',
    title: t.title,
    detail: t.detail ?? '',
    // 查询侧已 exclude_status=archived；五态与 LogType 一一对应
    type: t.status as LogType,
    priority: t.priority,
    created_at: t.created_at ?? '',
    start_time: t.started_at,
    end_time: t.ended_at,
    duration_min: t.spent_min,
    due_date: t.due_date,
    link: t.link,
    tags: t.tags ?? [],
    subtasks: (t.subtasks ?? []).map((s) => ({
      id: s.id,
      log_id: t.id,
      title: s.title,
      done: s.done ? 1 : 0,
      created_at: '',
    })),
    source_template_id: null,
  }
}

/**
 * LogForm 产物 → TaskPatchPayload（编辑保存）。
 * 空串 → null：PATCH 是「显式 null 清空」语义（后端 exclude_unset），
 * 传 '' 会把 due_date 写成空串而不是清空。
 */
export function patchFromLogPayload(p: LogCreatePayload): TaskPatchPayload {
  return {
    title: p.title,
    detail: p.detail || null,
    status: p.type,
    priority: p.priority,
    project: p.project || null,
    due_date: p.due_date || null,
    link: p.link || null,
    tags: p.tags,
  }
}

/**
 * LogForm 产物 → TaskCreatePayload（快速记录）。
 * `work_date` 必须显式传：服务端无默认值，不传则新行 work_date=NULL，
 * 永远进不了今日 feed（§四.9）。
 */
export function createFromLogPayload(p: LogCreatePayload, workDate: string): TaskCreatePayload {
  // title 在 Create 里必填（Patch 是 Partial），显式回填收窄掉 undefined
  return { ...patchFromLogPayload(p), title: p.title, work_date: workDate }
}
