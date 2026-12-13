/** 工作流规则（自动化引擎）类型，与后端 schemas/workflow.py 对齐（TD-32：tasks 口径）。 */
import type { LogType, Priority } from './log'

export type TriggerType =
  'task_created' | 'task_updated' | 'status_changed' | 'timer_stopped' | 'focus_added'

export type ActionKind =
  'set_status' | 'set_priority' | 'add_tag' | 'add_subtask' | 'create_task' | 'notify'

/** 条件之间为 AND 关系，留空表示不限制。 */
export interface RuleConditions {
  status?: LogType
  priority?: Priority
  project_contains?: string
  title_contains?: string
  tag?: string
  min_spent_min?: number
}

export interface RuleAction {
  kind: ActionKind
  /** set_status / set_priority / add_tag / add_subtask / notify 的取值或文案 */
  value?: string
  /** create_task 专用 */
  title?: string
  status?: LogType
  project?: string
}

export interface WorkflowRule {
  id: number
  name: string
  trigger: TriggerType | string
  conditions: RuleConditions
  actions: RuleAction[]
  active: number
  run_count: number
  last_run_at: string | null
  created_at: string
}

export interface RulePayload {
  name: string
  trigger: TriggerType
  conditions: RuleConditions
  actions: RuleAction[]
}

export interface RuleUpdatePayload {
  name?: string
  trigger?: TriggerType
  conditions?: RuleConditions
  actions?: RuleAction[]
  active?: boolean
}

export interface WorkflowEvent {
  id: number
  rule_id: number | null
  rule_name: string | null
  message: string
  created_at: string
}

export interface DryRunResult {
  matched: boolean
  sample_task_id: number | null
  sample_task_title: string | null
  actions: string[]
  reason: string
}

export const TRIGGER_META: Record<TriggerType, { label: string; icon: string }> = {
  task_created: { label: '任务创建时', icon: '＋' },
  task_updated: { label: '任务更新时', icon: '✎' },
  status_changed: { label: '状态流转时', icon: '⇄' },
  timer_stopped: { label: '计时结束时', icon: '⏱' },
  focus_added: { label: '专注写入时', icon: '◔' },
}

export const ACTION_META: Record<ActionKind, { label: string; icon: string; valueHint: string }> = {
  set_status: { label: '设置状态', icon: '◐', valueHint: '选择目标状态' },
  set_priority: { label: '设置优先级', icon: '⚑', valueHint: '选择优先级' },
  add_tag: { label: '添加标签', icon: '#', valueHint: '例如：auto-bug' },
  add_subtask: { label: '添加子任务', icon: '☰', valueHint: '例如：写复盘笔记' },
  create_task: { label: '创建新任务', icon: '＋', valueHint: '新任务标题' },
  notify: { label: '发送提醒', icon: '✦', valueHint: '提醒文案' },
}

export const TRIGGERS = Object.keys(TRIGGER_META) as TriggerType[]

export const ACTION_KINDS = Object.keys(ACTION_META) as ActionKind[]

/** 需要额外填写「新任务标题」的动作。 */
export function isCreateTask(kind: ActionKind): boolean {
  return kind === 'create_task'
}
