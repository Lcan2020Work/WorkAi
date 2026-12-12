/**
 * 文件桥后端副本类型（M2-C，对齐 `backend/app/modules/info/schemas.py` files 段）。
 *
 * 两种根的身份不要混用：桌面端执行真源在主进程（`BridgeRoot.id` 是 uuid，
 * `types/bridge.d.ts`），后端 `FileRoot.id` 是整数副本键——按 `path` 关联两份。
 * `stale` 是**读时判定**：目录被删除/改名后接口即时反映，不改库存档。
 */

export interface FileRoot {
  id: number
  owner_id: number | null
  label: string
  path: string
  realpath: string
  status: string
  /** 目录已失效 → 列表标 stale，提示重新登记（LOCAL-BRIDGE §四） */
  stale: boolean
  last_scan_at: string | null
  /** 该根下 file_nodes 行数（懒加载树的索引规模提示） */
  node_count: number
}

export interface FileRootRegisterPayload {
  path: string
  realpath?: string | null
  label?: string | null
}

export interface FileIndexEntry {
  rel_path: string
  name: string
  is_dir: boolean
  size?: number | null
  mtime?: string | null
}

export interface FileIndexPayload {
  root_id: number
  /** 本轮扫描开始时刻（UTC ISO）：full 模式 final 批以此时间下界删除本轮未出现的行 */
  scan_started_at?: string | null
  final: boolean
  /** full（缺省）= 末页全量 diff；incremental（TD-33）= 只提交变更 + removed 清单 */
  mode: 'full' | 'incremental'
  entries: FileIndexEntry[]
  /** 删除清单（rel_path；增量模式专用，与 entries 同窗口分页） */
  removed?: string[]
}

export interface FileIndexResult {
  root_id: number
  mode: 'full' | 'incremental'
  upserted: number
  deleted: number
  total: number
  final: boolean
}

export interface FileAuditPayload {
  op: 'open-path' | 'show-item' | 'list' | 'scan' | 'remove-root'
  result: 'ok' | 'denied'
  code?: string | null
  root_label?: string | null
  rel_path?: string | null
}