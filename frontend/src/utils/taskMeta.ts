import type { OutcomeKind, TaskStatus } from '@/types/task'

/**
 * 任务侧的展示元信息（M1 B1 成果打标闭环新建）。
 *
 * 为什么单独一个 util 而不是塞进 `logMeta.ts`：那边是 legacy `log_entries` 的五态
 * （`LogType`），这里是规范化 `tasks` 的六态（多 `archived`）+ 成果五类。两套状态集
 * 不同名不同值，混在一个 map 里会让 `archived` 查不到而渲染 undefined。
 *
 * `OUTCOME_KIND_LIST` 的顺序与后端 `OUTCOME_KINDS`（`db/models/work.py`）逐项一致；
 * 键名打错一个字母的后果是「永远不计数且不报错」（成果卡靠 json_extract 投影），
 * 所以这里用 `OutcomeKind` 类型锁住，编译期就红。
 */
export const OUTCOME_KIND_LIST: OutcomeKind[] = [
  'report',
  'material',
  'content',
  'customer',
  'experience',
]

/** 成果五类中文名，与 nav「工作成果」planned 清单逐项对应。 */
export const OUTCOME_LABELS: Record<OutcomeKind, string> = {
  report: '汇报',
  material: '资料',
  content: '内容',
  customer: '客户',
  experience: '沉淀',
}

export interface TaskStatusMeta {
  label: string
  tone: 'emerald' | 'cyan' | 'amber' | 'rose' | 'slate'
}

/** 六态语义映射（比 legacy 五态多 archived）。tone 复用 status-badge 的既有配色。 */
export const TASK_STATUS_META: Record<TaskStatus, TaskStatusMeta> = {
  done: { label: '已完成', tone: 'emerald' },
  doing: { label: '进行中', tone: 'cyan' },
  todo: { label: '待办', tone: 'amber' },
  blocked: { label: '阻塞', tone: 'rose' },
  note: { label: '备注', tone: 'slate' },
  archived: { label: '归档', tone: 'slate' },
}

/** 行是否带任一成果标记（成果卡 flagged 的本地同口径计数，仅用于本页 tally）。 */
export function hasAnyFlag(flags: Partial<Record<OutcomeKind, boolean>> | null): boolean {
  return Boolean(flags && OUTCOME_KIND_LIST.some((k) => flags[k]))
}
