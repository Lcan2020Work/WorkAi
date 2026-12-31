/**
 * 全量 task 实体缓存（B6 / 工作中心 §四.12，D-11）。
 *
 * 这一层是 TD-13 的正解：离线期间**新建的实体也要出现在列表里**，而不是等它同步成功
 * 才凭空冒出来（旧行为：写请求入队成功但本地无行 → 用户以为记录没建，重建一条 → 重复数据）。
 *
 * 三条设计约束，都是取证时撞出来的：
 * 1. **双键 `srv:{id}` / `loc:{ref_uuid}`**：后端 `serialize()` 不输出 `client_uuid`
 *    （TD-30 同族坑），且该列可 NULL（历史行），所以它不能当主键；离线新建行在服务端
 *    落定前只有本地引用 `ref_uuid`。
 * 2. **离线新建行的 id 是负数占位**（`nextLocalId()`）：保持 `Task.id: number` 不变，
 *    适配层/子组件零改动；负数永远不会被拼进 URL（写路径按 `isLocalRow` 分支走队列）。
 * 3. **逐条应用成功才推进游标**（TD-14）：半批失败就停在原地，下次重拉，绝不跳号。
 *
 * 不做的事（§四.12 实施约束 ④）：subtasks 数组内字段级合并、多设备冲突中心。
 * M2-B：captures/materials/events 三类走 `stores/infoCache.ts`（同款双键），
 * 本 store 的 `applyOp` / `applyChange` 只做转发，不在此处混入三套字段语义。
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

import { fetchChanges } from '@/api/sync'
import { getTask, listTasks } from '@/api/tasks'
import { useInfoCacheStore } from '@/stores/infoCache'
import type { ChangeItem, OutboxOp } from '@/types/sync'
import type { OutcomeFlags, Task, TaskSubtask } from '@/types/task'
import { todayStr } from '@/utils/date'
import * as idb from '@/utils/idb'

export interface CachedTask extends Task {
  /** 缓存主键：`srv:{id}`（服务端实体）或 `loc:{ref_uuid}`（离线新建、尚未 applied）。 */
  key: string
  /** 离线新建行的本地引用；服务端行为 null。 */
  ref_uuid: string | null
  /** 软删墓碑时间（变更流 delete 的 ts 或本地入队时刻）；null = 活行。 */
  deleted_at: string | null
}

const srvKey = (id: number) => `srv:${id}`
const locKey = (ref: string) => `loc:${ref}`

/** 离线新建行（负 id 占位，服务端不存在这条实体）。 */
export function isLocalRow(row: Pick<Task, 'id'> | null | undefined): boolean {
  return Boolean(row && row.id < 0)
}

/** naive UTC 串（库里口径，ADR-011）：本地乐观写也要能被 `asUtcDate` 正确解析。 */
function nowUtcNaive(): string {
  return new Date().toISOString().slice(0, 19)
}

/** 与后端 `stop_timer` 同式（负值兜底 1 分钟）：本地先算的时长必须与服务端一致，否则同步后数字会跳。 */
function timerMinutes(startedAt: string, endedAt: string): number {
  const ms = new Date(`${endedAt}Z`).getTime() - new Date(`${startedAt}Z`).getTime()
  return Math.max(1, Math.round(ms / 60000))
}

export const useEntityCacheStore = defineStore('entityCache', () => {
  const rows = ref<CachedTask[]>([])
  /** idb 装载完成（未就绪时列表读缓存会显示空，视图据此走骨架而不是「没有记录」）。 */
  const hydrated = ref(false)
  /** 首次全量基线已完成（游标 > 0 或有行）。 */
  const baselined = ref(false)
  /** 缓存未命中单行补齐的失败数（只作可观测性，不静默吞）。 */
  const lastPullError = ref<string | null>(null)
  /** outbox 里未落定的目标（服务端 id / 本地引用），由 stores/offline 单向推入 —— 视图据此打「待同步」。 */
  const pendingIds = ref<number[]>([])
  const pendingRefs = ref<string[]>([])

  let hydrateOnce: Promise<void> | null = null

  function index() {
    return new Map(rows.value.map((r) => [r.key, r]))
  }

  async function hydrate(): Promise<void> {
    if (hydrated.value) return
    if (!hydrateOnce) {
      hydrateOnce = (async () => {
        rows.value = (await idb.tasksAll<CachedTask>()).filter(
          (r) => r && typeof r.key === 'string',
        )
        hydrated.value = true
      })()
    }
    return hydrateOnce
  }

  /** 写内存 + 落 idb。行按 key 覆盖，保持数组顺序稳定（渲染靠 orderRows，不靠插入序）。 */
  async function put(row: CachedTask): Promise<void> {
    const at = rows.value.findIndex((r) => r.key === row.key)
    if (at >= 0) rows.value.splice(at, 1, row)
    else rows.value = [...rows.value, row]
    await idb.tasksPut(row)
  }

  async function putMany(next: CachedTask[]): Promise<void> {
    if (!next.length) return
    const byKey = index()
    for (const row of next) byKey.set(row.key, row)
    rows.value = [...byKey.values()]
    await idb.tasksPutMany(next)
  }

  async function drop(key: string): Promise<void> {
    rows.value = rows.value.filter((r) => r.key !== key)
    await idb.tasksDelete(key)
  }

  function find(key: string): CachedTask | undefined {
    return rows.value.find((r) => r.key === key)
  }

  /** 按 id 取行：先 srv 行，再退到离线新建行（负 id，settle 迁移后会自动变成 srv 行）。 */
  function byId(id: number): CachedTask | undefined {
    return find(srvKey(id)) ?? rows.value.find((r) => r.key.startsWith('loc:') && r.id === id)
  }

  /** 按本地引用取行（离线新建、尚未 applied 的那条）。 */
  function byRef(ref: string): CachedTask | undefined {
    return find(locKey(ref))
  }

  /** 服务端响应（列表页 / 单行 / 写返回）→ 缓存行。服务端权威：墓碑清掉，键换成 srv。 */
  function toRow(task: Task, prev?: CachedTask): CachedTask {
    return {
      ...task,
      tags: task.tags ?? [],
      subtasks: (task.subtasks ?? []) as TaskSubtask[],
      outcome_flags: (task.outcome_flags ?? null) as OutcomeFlags | null,
      key: srvKey(task.id),
      ref_uuid: prev?.ref_uuid ?? null,
      deleted_at: null,
    }
  }

  async function mirrorTasks(items: Task[]): Promise<void> {
    const prev = index()
    await putMany(items.map((t) => toRow(t, prev.get(srvKey(t.id)))))
  }

  /** 单条写返回（PATCH/POST 的整行）顺手镜像，视图不必再拉一次。 */
  async function applyTask(task: Task | null | undefined): Promise<void> {
    if (!task || typeof task.id !== 'number') return
    await mirrorTasks([task])
  }

  /** 离线新建的本地行：默认值照 `models/work.py`（status=todo / priority=normal / 计数 0）。 */
  function localRow(ref: string, payload: Record<string, unknown>): CachedTask {
    const stamp = nowUtcNaive()
    return {
      id: nextLocalId(),
      title: String(payload.title ?? '（未命名）'),
      detail: (payload.detail as string | null | undefined) ?? null,
      status: (payload.status as string | undefined) ?? 'todo',
      priority: (payload.priority as string | undefined) ?? 'normal',
      work_date: (payload.work_date as string | null | undefined) ?? todayStr(),
      due_date: (payload.due_date as string | null | undefined) ?? null,
      project_id: null, // 服务端按名建项目/映射，本地拿不到 id（§四.9 同款边界）
      project: (payload.project as string | null | undefined) ?? null,
      link: (payload.link as string | null | undefined) ?? null,
      external_ref: (payload.external_ref as string | null | undefined) ?? null,
      source: (payload.source as string | null | undefined) ?? 'manual',
      plan_min: Number(payload.plan_min ?? 0) || 0,
      spent_min: 0,
      is_key: Boolean(payload.is_key),
      sort_order: 0,
      outcome_flags: (payload.outcome_flags as OutcomeFlags | null | undefined) ?? null,
      tags: Array.isArray(payload.tags) ? (payload.tags as string[]) : [],
      subtasks: [],
      started_at: null,
      ended_at: null,
      completed_at: null,
      created_at: stamp,
      updated_at: stamp,
      version: 1,
      key: locKey(ref),
      ref_uuid: ref,
      deleted_at: null,
    }
  }

  /** 负数 id 递减分配：与自增的服务端 id 天然不重叠，且永不进 URL。 */
  function nextLocalId(): number {
    const min = rows.value.reduce((m, r) => Math.min(m, r.id), 0)
    return min - 1
  }

  /**
   * 入队即应用（optimistic 的全部含义，§四.12 写路径）。
   *
   * 刻意不给 subtask_* 造本地临时行：子任务的 id 由服务端分配，编一个负数 id 会让
   * 「勾一下刚加的这条子任务」变成一条服务端必然 404 的操作（幻影漂移，TD-32 同族）。
   * 未同步的子任务在同步面板里看得见，父行带「待同步」徽章——不装、也不丢。
   */
  async function applyOp(op: OutboxOp): Promise<void> {
    // M2-B：非 task 实体转 infoCache（双键 / 负 id / 落定迁移同款，见该文件头注释）
    if (op.entity === 'capture' || op.entity === 'material' || op.entity === 'event') {
      return useInfoCacheStore().applyOp(op)
    }
    // M3-B：复盘无本地乐观行（编辑器自管编辑态 + localStorage 暂存），
    // 绝不把它造进任务缓存——settle 时的 migrateKey 对无行 ref 是 no-op，都是安全的。
    if (op.entity === 'review' || op.entity === 'experience') return
    if (op.entity === 'unknown' || op.legacy) return
    const payload = { ...(op.payload ?? {}) }
    delete payload.base_version
    if (op.op === 'create') {
      const ref = op.ref_uuid ?? (payload.client_uuid as string | undefined)
      if (!ref || byRef(ref)) return
      await put(localRow(ref, payload))
      return
    }
    const row = op.ref_uuid && !op.entity_id ? byRef(op.ref_uuid) : byId(Number(op.entity_id))
    if (!row) return
    const stamp = nowUtcNaive()
    switch (op.op) {
      case 'update':
        await put({ ...row, ...payload, key: row.key, updated_at: stamp })
        return
      case 'delete':
        await put({ ...row, deleted_at: stamp, key: row.key, updated_at: stamp })
        return
      case 'restore':
        await put({ ...row, deleted_at: null, key: row.key, updated_at: stamp })
        return
      case 'focus': {
        const minutes = Number(op.minutes ?? payload.minutes ?? 0) || 0
        await put({
          ...row,
          spent_min: (row.spent_min || 0) + minutes,
          key: row.key,
          updated_at: stamp,
        })
        return
      }
      case 'timer_start':
        await put({
          ...row,
          started_at: (payload.at as string | undefined) ?? stamp,
          ended_at: null,
          key: row.key,
          updated_at: stamp,
        })
        return
      case 'timer_stop': {
        const ended = (payload.at as string | undefined) ?? stamp
        const added = row.started_at ? timerMinutes(row.started_at, ended) : 0
        await put({
          ...row,
          ended_at: ended,
          spent_min: (row.spent_min || 0) + added,
          key: row.key,
          updated_at: stamp,
        })
        return
      }
      default:
        // subtask_* / 未识别 op：服务端权威，见函数头注释
        return
    }
  }

  /**
   * create 落定后把 `loc:` 行迁成 `srv:` 行（§四.12 写路径，与 ref_uuid 回填同一处）。
   * 不迁移会留下两条同实体行——列表里出现重复，比不出现更难解释。
   */
  async function migrateKey(ref: string, entityId: number): Promise<void> {
    const row = byRef(ref)
    if (!row || !entityId) return
    const stale = find(srvKey(entityId))
    if (stale) await drop(stale.key)
    await drop(row.key)
    await put({ ...row, id: entityId, key: srvKey(entityId), ref_uuid: null, version: row.version })
  }

  /** 单条变更应用；返回 false = 这条没落地，游标不许越过它（TD-14）。 */
  async function applyChange(change: ChangeItem): Promise<boolean> {
    if (change.entity_type !== 'task') {
      // M2-B：信息域三类由 infoCache 应用；project 等其余实体 no-op 但推进游标
      if (
        change.entity_type === 'capture' ||
        change.entity_type === 'material' ||
        change.entity_type === 'event'
      ) {
        return useInfoCacheStore().applyChange(change)
      }
      return true
    }
    const id = Number(change.entity_id)
    if (!Number.isFinite(id)) return true
    const patch = (change.patch ?? {}) as Record<string, unknown>
    const row = byId(id)
    if (change.op === 'create') {
      // create 的 patch 就是 serialize() 全量，够造一行
      const full = { ...(patch as unknown as Task), id }
      if (typeof full.title !== 'string') return await backfill(id)
      await put(toRow(full, row))
      return true
    }
    if (change.op === 'delete') {
      if (row) await put({ ...row, deleted_at: change.ts ?? nowUtcNaive(), key: row.key })
      return true
    }
    if (change.op === 'restore') {
      if (row) await put({ ...row, deleted_at: null, key: row.key, ...stripId(patch) })
      return true
    }
    if (row) {
      await put({ ...row, ...patch, key: row.key, id: row.id })
      return true
    }
    // update 打不到行：可能是基线之后新建的（本设备没收到 create），补取单行
    return backfill(id)
  }

  function stripId(patch: Record<string, unknown>): Record<string, unknown> {
    const { id: _id, ...rest } = patch
    return rest
  }

  /** 变更流只带 patch，缺整行时按 id 单取补齐；服务端 404（已彻底删/不可见）算应用完成。 */
  async function backfill(id: number): Promise<boolean> {
    try {
      const task = await getTask(id)
      if (task) await put(toRow(task, byId(id)))
      return true
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status
      if (status === 404) return true
      lastPullError.value = (err as Error).message
      return false // 网络/5xx：停在这条，游标不推进，下次重拉
    }
  }

  /** 增量应用（TD-14 收口）：逐条成功才 metaSet('cursor')，中断不跳号。 */
  async function applyChanges(since: number): Promise<{ applied: number; cursor: number }> {
    let cursor = since
    let applied = 0
    // 轮次上限是防御网：后端 has_more 若永远为真（持续写入），这里不能变成死循环
    for (let round = 0; round < 20; round += 1) {
      const pulled = await fetchChanges(cursor, 200)
      if (!pulled.changes.length) break
      for (const change of pulled.changes) {
        if (!(await applyChange(change))) {
          await idb.metaSet('cursor', cursor)
          return { applied, cursor }
        }
        applied += 1
        cursor = Math.max(cursor, change.cursor)
        await idb.metaSet('cursor', cursor)
      }
      if (!pulled.has_more) break
    }
    return { applied, cursor }
  }

  /**
   * 首次基线（§四.12 存储/首次基线行）：先取服务端游标，再分页拉全量，最后把游标落到基线值。
   * 顺序反了会把「拉取期间发生的变更」当成已应用——那是真的丢数据。
   */
  async function ensureBaseline(serverCursor: number): Promise<void> {
    await hydrate()
    const stored = (await idb.metaGet<number>('cursor')) ?? 0
    const hasBaseline = stored > 0 && rows.value.length > 0
    baselined.value = hasBaseline
    if (hasBaseline) return
    // 游标丢失但缓存非空（IDB 被部分清理）→ 丢掉半本书，重走基线
    if (rows.value.length) {
      await Promise.all(rows.value.map((r) => idb.tasksDelete(r.key)))
      rows.value = []
    }
    let cursor: string | null = null
    for (let page = 0; page < 50; page += 1) {
      const pulled = await listTasks({ size: 200, cursor: cursor ?? undefined })
      await mirrorTasks(pulled.items)
      cursor = pulled.nextCursor
      if (!cursor) break
    }
    await idb.metaSet('cursor', serverCursor)
    baselined.value = true
  }

  /**
   * M5-E / min_cursor 跳窗重建基线：服务端 change_log 已压缩、本机游标 < min_cursor 时，
   * 增量流里已被删掉的段永远拉不到，只能重拉全量 listTasks 重建 srv 行。
   * 红线（PROD §5.5）：**不清本地库**——离线未落定的 loc: 行原样保留（那是没上传的数据）；
   * 本地有而服务端已没有的 srv 行打墓碑（deleted_at）而不是删行，本地库保持完整。
   */
  async function rebaseline(serverCursor: number): Promise<void> {
    await hydrate()
    const seen = new Set<string>()
    let cursor: string | null = null
    for (let page = 0; page < 50; page += 1) {
      const pulled = await listTasks({ size: 200, cursor: cursor ?? undefined })
      await mirrorTasks(pulled.items)
      for (const item of pulled.items) seen.add(srvKey(item.id))
      cursor = pulled.nextCursor
      if (!cursor) break
    }
    const stamp = nowUtcNaive()
    const stale = rows.value.filter(
      (r) => r.key.startsWith('srv:') && !r.deleted_at && !seen.has(r.key),
    )
    if (stale.length) {
      await putMany(stale.map((r) => ({ ...r, deleted_at: stamp })))
    }
    await idb.metaSet('cursor', serverCursor)
    baselined.value = true
  }

  /** 与服务端谓词等价：`deleted_at IS NULL` + `work_date = date`（`func.date(work_date) = ?`）+ 排 archived。 */
  function active(): CachedTask[] {
    return rows.value.filter((r) => !r.deleted_at)
  }

  function orderRows(list: CachedTask[]): CachedTask[] {
    return [...list].sort((a, b) => {
      // 服务端行按 id 倒序（与 `/tasks` 的 `ORDER BY id DESC` 等价）；
      // 离线新建行（负 id）本身比任何服务端行都新，整组置顶，组内按创建时间倒序。
      if (isLocalRow(a) !== isLocalRow(b)) return isLocalRow(a) ? -1 : 1
      if (isLocalRow(a)) {
        const stamp = (b.created_at ?? '').localeCompare(a.created_at ?? '')
        return stamp || a.id - b.id
      }
      return b.id - a.id
    })
  }

  interface QueryOptions {
    date?: string
    status?: string
    excludeStatus?: string[]
  }

  /** 明细页/首屏共用的读源过滤：不发明服务端没有的语义（q/项目名过滤留给视图）。 */
  function query(options: QueryOptions = {}): CachedTask[] {
    const excluded = new Set(options.excludeStatus ?? [])
    return orderRows(
      active().filter(
        (r) =>
          (!options.date || (r.work_date ?? '') === options.date) &&
          (!options.status || r.status === options.status) &&
          (!excluded.size || !excluded.has(r.status)),
      ),
    )
  }

  /** 单行向服务端对账：冲突处理完 / 丢弃本地改动后，屏幕上不能留着没生效的乐观值。 */
  async function refreshRow(id: number): Promise<void> {
    if (!(id > 0)) return
    const task = await getTask(id)
    if (task) await put(toRow(task, byId(id)))
  }

  /** 服务端 DELETE 成功（响应是 data:null 无整行），手动打墓碑。 */
  async function markDeleted(id: number): Promise<void> {
    const row = byId(id)
    if (row) await put({ ...row, deleted_at: nowUtcNaive(), key: row.key })
  }

  /**
   * 直接更新本地行（§四.12 本地行编辑）：
   * 不经过 applyOp（那用于乐观入队），只改缓存行字段。
   * 配合 offline.mergeIntoCreateOp 使用，保证服务端最终收到的 create 包含所有编辑。
   */
  async function updateLocal(key: string, patch: Record<string, unknown>): Promise<void> {
    const row = find(key)
    if (!row) return
    await put({ ...row, ...patch, key: row.key, updated_at: nowUtcNaive() })
  }

  /** 完全移除本地行（删掉尚未同步的离线新建）。 */
  async function dropRow(key: string): Promise<void> {
    await drop(key)
  }

  function markPending(ids: number[], refs: string[]) {
    pendingIds.value = ids
    pendingRefs.value = refs
  }

  /** 「待同步」徽章：从 outbox 派生，不在行上存状态位（清理只有一处）。 */
  function isPending(row: Pick<CachedTask, 'id' | 'ref_uuid'>): boolean {
    if (row.ref_uuid && pendingRefs.value.includes(row.ref_uuid)) return true
    return row.id > 0 && pendingIds.value.includes(row.id)
  }

  return {
    rows,
    hydrated,
    baselined,
    lastPullError,
    pendingIds,
    pendingRefs,
    hydrate,
    byId,
    byRef,
    applyTask,
    mirrorTasks,
    applyOp,
    migrateKey,
    applyChange,
    applyChanges,
    ensureBaseline,
    rebaseline,
    refreshRow,
    markDeleted,
    updateLocal,
    dropRow,
    query,
    active,
    markPending,
    isPending,
  }
})
