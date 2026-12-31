/**
 * 离线同步（outbox）类型：与后端 app/schemas/sync.py 一一对应。
 *
 * 核心语义（ADR-004）：客户端把「做了什么」记成操作流，而不是「发哪个 HTTP 请求」。
 * 好处是断网/崩溃后可以整批重发，服务端用 client_op_id 幂等去重，永远不会静默丢数据。
 */

/** 已接入同步协议的实体（后端 `_HANDLERS`：task/capture/material/event/project，M2-A 起五实体；
 * M3-A 增 review/experience，M3-B 前端接通 review）；
 * 'unknown' = 旧接口（/templates、capture 跨表动作等）尚未协议化，走原样重放。 */
export type SyncEntity =
  | 'task'
  | 'capture'
  | 'material'
  | 'event'
  | 'project'
  | 'review'
  | 'experience'
  | 'unknown'
/** 五新 op 自 B5（D-9 / §四.11）：计时 payload 携带入队时捕获的客户端 at。 */
export type SyncOpKind =
  | 'create'
  | 'update'
  | 'delete'
  | 'restore'
  | 'focus'
  | 'timer_start'
  | 'timer_stop'
  | 'subtask_add'
  | 'subtask_update'
  | 'subtask_delete'
/** 服务端返回的单条结果状态。 */
export type OpStatus = 'applied' | 'duplicate' | 'conflict' | 'failed'
/** 本地 outbox 条目的状态机。 */
export type OutboxState = 'pending' | 'inflight' | 'failed' | 'conflict'

export interface OutboxOp {
  /** 幂等键：客户端生成，重发不变。 */
  client_op_id: string
  entity: SyncEntity
  op: SyncOpKind
  /** 服务端 id；离线新建时为空，用 ref_uuid 关联。 */
  entity_id?: number | null
  /** 离线新建实体的本地引用。 */
  ref_uuid?: string | null
  /** 乐观锁基线，update 用。 */
  base_version?: number | null
  payload?: Record<string, unknown> | null
  minutes?: number | null
  kind?: string | null
  /** 未协议化的旧接口原样重放用（B5 后只剩模板 /templates，协议化属 M2）。 */
  legacy?: { method: string; url: string; data?: unknown } | null
  /** 给人看的摘要，如「新建：写周报」。 */
  summary: string
  state: OutboxState
  attempts: number
  last_error?: string | null
  ts: number
  updated_at?: number | null
}

/** 发给 POST /sync/push 的单条（不带本地状态字段）。 */
export interface PushOp {
  client_op_id: string
  entity: SyncEntity
  op: SyncOpKind
  entity_id?: number | null
  ref_uuid?: string | null
  client_uuid?: string | null
  base_version?: number | null
  payload?: Record<string, unknown> | null
  minutes?: number | null
  kind?: string | null
}

export interface OpResult {
  client_op_id: string
  entity: string
  op: string
  status: OpStatus
  entity_id?: number | null
  ref_uuid?: string | null
  version?: number | null
  server_version?: number | null
  error?: { code: string; message: string } | null
  details?: Record<string, unknown> | null
}

export interface PushResult {
  results: OpResult[]
  applied: number
  duplicates: number
  conflicts: number
  failures: number
  server_cursor: number
  min_cursor?: number
  open_conflicts: number
  server_time?: string | null
  device?: SyncDeviceInfo | null
}

/** M5-E / TD-21：本设备登记信息（/sync/state 与 push 响应的 device 字段）。 */
export interface SyncDeviceInfo {
  device_key: string
  name?: string | null
  platform?: string | null
  last_cursor: number
  last_pushed_at?: string | null
  last_seen_at?: string | null
}

export interface SyncStateInfo {
  server_cursor: number
  /** M5-E：change_log 压缩水位；本机游标 < min_cursor 时走全量基线（不清本地库）。 */
  min_cursor?: number
  open_conflicts: number
  server_time?: string | null
  device?: SyncDeviceInfo | null
}

export interface ChangeItem {
  cursor: number
  entity_type: string
  entity_id: string
  op: string
  patch?: Record<string, unknown> | null
  version?: number | null
  ts?: string | null
}

export interface PullResult {
  changes: ChangeItem[]
  next_cursor: number
  has_more: boolean
  min_cursor?: number
  server_time?: string | null
}

export interface ConflictItem {
  id: number
  entity_type: string
  entity_id: string
  reason: string
  base_version?: number | null
  device_id?: string | null
  /** B6 / TD-15：精确匹配 outbox 冲突条目 ↔ 服务端 sync_conflicts 行，避免销错行。 */
  client_op_id?: string | null
  created_at?: string | null
}

export interface ConflictSummary {
  open: number
  items: ConflictItem[]
}

/** B6 / TD-15：冲突解决策略，对应 POST /sync/conflicts/{id}/resolve 的 resolution 参数。 */
export type ConflictResolution = 'local' | 'remote' | 'merged' | 'discarded'

/** B6 / TD-15：单条冲突的两端全量内容（GET /sync/conflicts/{id} 返回）。 */
export interface ConflictDetail {
  id: number
  entity_type: string
  entity_id: string
  reason: string
  base_version?: number | null
  device_id?: string | null
  client_op_id?: string | null
  created_at?: string | null
  resolution?: string | null
  resolved_at?: string | null
  /** 客户端尝试推的字段集（来自 op.payload）。 */
  local_patch?: Record<string, unknown> | null
  /** 服务端当时整行快照（来自 serialize()）。 */
  server_snapshot?: Record<string, unknown> | null
}
