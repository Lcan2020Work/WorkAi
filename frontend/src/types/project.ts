/**
 * 项目类型（与 `backend/app/schemas/project.py` 对齐）。
 * M1 只读；M2-A 起后端已解锁写接口（sync 协议认 `entity:'project'` 后才允许，见信息管理 §五）。
 *
 * 注意 `Project` 与首屏卡片里的 `ProjectItem`（见 types/overview.ts）**形状不同**：
 * 接口是 `{...字段, stats: {...}}` 嵌套，卡片是把 total/done/progress 摊平进对象。
 * 两者不是同一份数据的两种投影，别在组件里互相赋值或「顺手统一」——卡片那份是
 * 服务端装配出来的快照，字段更少且语义固定（§四.4）。
 *
 * 时间是 naive UTC 串（与 /tasks 同约定，不带 Z），解析走 `asUtcDate`。
 */
export interface ProjectStats {
  total: number
  done: number
  doing: number
  blocked: number
  spent_min: number
  /** null = 无分母（显示「—」）；0 = 有分母但没做完。TD-27 修的就是把 note 算进分母。 */
  progress: number | null
  /** null = 没传 today 所以**没算**，不是「没有逾期」。谓词是 `COALESCE(due_date, work_date)`，
   *  与待办卡的 `work_date` 不同尺（§九 **D-6** 已定案：本列文案写「超期未交付」，待办侧写
   *  「欠账」，两个数字不得互相对账）。 */
  overdue_count: number | null
}

export interface Project {
  id: number
  name: string
  code: string | null
  description: string | null
  status: string
  color: string | null
  root_path: string | null
  open_command: string | null
  owner_name: string | null
  start_date: string | null
  target_date: string | null
  version: number
  created_at: string | null
  updated_at: string | null
  /** M1 恒 false：Local Bridge（一键打开目录）属 M2，字段有值 ≠ 按钮可用。 */
  openable: boolean
  /** `with_stats=false` 时为 null：省掉 N 次聚合查询。 */
  stats: ProjectStats | null
}

export type ProjectStatus = 'active' | 'archived' | 'paused' | string

// ── 写接口（M2-A 解锁）：空名由服务层回 PROJECT_NAME_REQUIRED，重名 409 ──────
export interface ProjectCreatePayload {
  name: string
  code?: string | null
  description?: string | null
  status?: string
  color?: string | null
  root_path?: string | null
  open_command?: string | null
  owner_name?: string | null
  start_date?: string | null
  target_date?: string | null
  /** 离线新建的本地引用（sync 幂等回映射用）。 */
  client_uuid?: string
}

export interface ProjectPatchPayload {
  name?: string
  code?: string | null
  description?: string | null
  status?: string
  color?: string | null
  root_path?: string | null
  open_command?: string | null
  owner_name?: string | null
  start_date?: string | null
  target_date?: string | null
  base_version?: number
}
