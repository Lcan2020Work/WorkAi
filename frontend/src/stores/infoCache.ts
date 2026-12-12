/**
 * 信息域实体缓存（M2-B，信息管理 §四「计划缓存策略」/ 照 B6 双键模式）。
 *
 * 三类实体（captures / materials / events）共用 `info` 一个 idb store，行上带 `entity`
 * 字段区分——三类字段形状差异大，嵌套在 `data` 里比摊平成一百个可选字段诚实。
 *
 * 与 entityCache（task）的分工：
 * - task 有**全量基线**（首屏 feed 是全局谓词，必须整库可见）；
 * - info 三页各自按自身过滤条件拉页，拉到即 `mirror` 入缓存——所以本 store 没有
 *   ensureBaseline 循环，`ensureBaseline` 只对 task 有意义。
 *
 * 双键与游标的纪律照抄 B6（工作中心 §四.12 / TD-14）：
 * 1. `srv:{id}` / `loc:{ref_uuid}` 双键；离线新建行负 id 占位，落定后 `migrateKey` 迁正。
 * 2. 变更流逐条应用；`applyChange` 返回 false 时游标停在该条（同 entityCache 语义）。
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

import { getCapture, getEvent, getMaterial } from '@/api/info'
import type {
  Capture,
  CaptureStatus,
  Event,
  EventStatus,
  Material,
  MaterialKind,
  MaterialStatus,
} from '@/types/info'
import type { ChangeItem, OutboxOp } from '@/types/sync'
import * as idb from '@/utils/idb'
import { normalizeTags } from '@/utils/tags'

export type InfoEntity = 'capture' | 'material' | 'event'

/** 缓存行：双键 + 墓碑 + 实体本体（实体原样嵌套，避免三类字段互相污染）。 */
export interface CachedInfoRow {
  /** 缓存主键：`srv:{id}`（服务端实体）或 `loc:{ref_uuid}`（离线新建、尚未 applied）。 */
  key: string
  entity: InfoEntity
  /** 离线新建行为负数占位（server id 尚未分配）。 */
  id: number
  ref_uuid: string | null
  /** 软删墓碑时间（变更流 delete 的 ts 或本地入队时刻）；null = 活行。 */
  deleted_at: string | null
  data: Capture | Material | Event
}

const srvKey = (id: number) => `srv:${id}`
const locKey = (ref: string) => `loc:${ref}`

function nowUtcNaive(): string {
  return new Date().toISOString().slice(0, 19)
}

/** 本地日历日 → UTC 半开区间 `[dayStart, dayEnd)`（naive UTC 串，字典序即时间序）。
 * 与服务端 `clock.day_bounds_utc` 同口径；events 离线窗口过滤的唯一依据。 */
function localDayBoundsUtc(date: string): [string, string] {
  const d = new Date(`${date}T00:00:00`)
  if (Number.isNaN(d.getTime())) return ['', '']
  const next = new Date(d)
  next.setDate(d.getDate() + 1)
  return [d.toISOString().slice(0, 19), next.toISOString().slice(0, 19)]
}

function isInfoEntity(value: string): value is InfoEntity {
  return value === 'capture' || value === 'material' || value === 'event'
}

export const useInfoCacheStore = defineStore('infoCache', () => {
  const rows = ref<CachedInfoRow[]>([])
  /** idb 装载完成（未就绪时三页走骨架而不是「没有记录」）。 */
  const hydrated = ref(false)
  /** outbox 里未落定的目标（服务端 id / 本地引用），由 stores/offline 单向推入。 */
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
        rows.value = (await idb.infoAll<CachedInfoRow>())
          .filter((r) => r && typeof r.key === 'string' && isInfoEntity(r.entity))
          // TD-36：旧缓存里 material.tags 是逗号串，装载时归一为数组（幂等，无需写回）
          .map((r) =>
            r.entity === 'material'
              ? { ...r, data: { ...(r.data as Material), tags: normalizeTags((r.data as Material).tags) } }
              : r,
          )
        hydrated.value = true
      })()
    }
    return hydrateOnce
  }

  async function put(row: CachedInfoRow): Promise<void> {
    const at = rows.value.findIndex((r) => r.key === row.key)
    if (at >= 0) rows.value.splice(at, 1, row)
    else rows.value = [...rows.value, row]
    await idb.infoPut(row)
  }

  async function putMany(next: CachedInfoRow[]): Promise<void> {
    if (!next.length) return
    const byKey = index()
    for (const row of next) byKey.set(row.key, row)
    rows.value = [...byKey.values()]
    await idb.infoPutMany(next)
  }

  async function drop(key: string): Promise<void> {
    rows.value = rows.value.filter((r) => r.key !== key)
    await idb.infoDelete(key)
  }

  function find(key: string): CachedInfoRow | undefined {
    return rows.value.find((r) => r.key === key)
  }

  function byId(entity: InfoEntity, id: number): CachedInfoRow | undefined {
    return (
      find(srvKey(id)) ??
      rows.value.find((r) => r.entity === entity && r.key.startsWith('loc:') && r.id === id)
    )
  }

  function byRef(ref: string): CachedInfoRow | undefined {
    return find(locKey(ref))
  }

  /** 服务端响应 → 缓存行。服务端权威：墓碑清掉，键换成 srv（同 entityCache.toRow）。 */
  function toRow(entity: InfoEntity, item: Capture | Material | Event, prev?: CachedInfoRow): CachedInfoRow {
    // TD-36：历史 change_log 的 create patch 里 material.tags 可能是逗号串，落缓存时归一
    const data =
      entity === 'material'
        ? { ...(item as Material), tags: normalizeTags((item as Material).tags) }
        : { ...item }
    return {
      key: srvKey(item.id),
      entity,
      id: item.id,
      ref_uuid: prev?.ref_uuid ?? null,
      deleted_at: null,
      data,
    }
  }

  /** 列表拉取即镜像（三页的读写同源入口）。 */
  async function mirror(entity: InfoEntity, items: (Capture | Material | Event)[]): Promise<void> {
    const prev = index()
    await putMany(items.map((item) => toRow(entity, item, prev.get(srvKey(item.id)))))
  }

  /** 负数 id 递减分配：与自增的服务端 id 天然不重叠，且永不进 URL。 */
  function nextLocalId(): number {
    const min = rows.value.reduce((m, r) => Math.min(m, r.id), 0)
    return min - 1
  }

  /** 离线新建的本地行：默认值照 `modules/info/schemas.py` 的缺省值（status 默认 pending / inbox / planned）。 */
  function localRow(entity: InfoEntity, ref: string, payload: Record<string, unknown>): CachedInfoRow {
    const stamp = nowUtcNaive()
    const id = nextLocalId()
    let data: Capture | Material | Event
    if (entity === 'capture') {
      data = {
        id,
        owner_id: null,
        kind: (payload.kind as Capture['kind'] | undefined) ?? 'text',
        content: String(payload.content ?? ''),
        url: (payload.url as string | null | undefined) ?? null,
        status: 'pending',
        filed_as: null,
        filed_ref: null,
        source: String(payload.source ?? 'manual'),
        created_at: stamp,
        updated_at: stamp,
        version: 1,
      }
    } else if (entity === 'material') {
      data = {
        id,
        owner_id: null,
        kind: (payload.kind as Material['kind'] | undefined) ?? 'note',
        title: String(payload.title ?? '（未命名）'),
        url: (payload.url as string | null | undefined) ?? null,
        file_root_id: (payload.file_root_id as number | null | undefined) ?? null,
        rel_path: (payload.rel_path as string | null | undefined) ?? null,
        body: (payload.body as string | null | undefined) ?? null,
        tags: normalizeTags(payload.tags),
        source: String(payload.source ?? 'manual'),
        status: 'inbox',
        created_at: stamp,
        updated_at: stamp,
        version: 1,
      }
    } else {
      data = {
        id,
        owner_id: null,
        title: String(payload.title ?? '（未命名）'),
        start_at: String(payload.start_at ?? stamp),
        end_at: (payload.end_at as string | null | undefined) ?? null,
        all_day: Boolean(payload.all_day),
        location: (payload.location as string | null | undefined) ?? null,
        note: (payload.note as string | null | undefined) ?? null,
        task_id: (payload.task_id as number | null | undefined) ?? null,
        status: (payload.status as EventStatus | undefined) ?? 'planned',
        // TD-37：离线新建的事件不属于任何重复系列（规则不进离线队列）
        recurrence_id: null,
        occurrence_date: null,
        created_at: stamp,
        updated_at: stamp,
        version: 1,
      }
    }
    return { key: locKey(ref), entity, id, ref_uuid: ref, deleted_at: null, data }
  }

  /** 入队即应用（乐观写；与 entityCache.applyOp 同语义，仅覆盖三实体的 CRUD）。 */
  async function applyOp(op: OutboxOp): Promise<void> {
    if (!isInfoEntity(op.entity) || op.legacy) return
    const entity = op.entity
    const payload = { ...(op.payload ?? {}) }
    delete payload.base_version
    // TD-36：升级前入队的旧 op 里 tags 是逗号串，应用前归一
    if (entity === 'material' && 'tags' in payload) payload.tags = normalizeTags(payload.tags)
    if (op.op === 'create') {
      const ref = op.ref_uuid ?? (payload.client_uuid as string | undefined)
      if (!ref || byRef(ref)) return
      await put(localRow(entity, ref, payload))
      return
    }
    const row = op.ref_uuid && !op.entity_id ? byRef(op.ref_uuid) : byId(entity, Number(op.entity_id))
    if (!row) return
    const stamp = nowUtcNaive()
    if (op.op === 'update') {
      await put({ ...row, data: { ...row.data, ...payload, updated_at: stamp } })
      return
    }
    if (op.op === 'delete') {
      await put({ ...row, deleted_at: stamp, data: { ...row.data, updated_at: stamp } })
    }
  }

  /** create 落定后把 `loc:` 行迁成 `srv:` 行（同 entityCache.migrateKey）。 */
  async function migrateKey(ref: string, entityId: number): Promise<void> {
    const row = byRef(ref)
    if (!row || !entityId) return
    const stale = find(srvKey(entityId))
    if (stale) await drop(stale.key)
    await drop(row.key)
    await put({ ...row, id: entityId, key: srvKey(entityId), ref_uuid: null, data: { ...row.data, id: entityId } })
  }

  /** 单条变更应用；返回 false = 这条没落地，游标不许越过它（TD-14）。 */
  async function applyChange(change: ChangeItem): Promise<boolean> {
    if (!isInfoEntity(change.entity_type)) return true // project 等不归本缓存：no-op 但推进
    const entity = change.entity_type
    await hydrate()
    const id = Number(change.entity_id)
    if (!Number.isFinite(id)) return true
    const patch = (change.patch ?? {}) as Record<string, unknown>
    const row = byId(entity, id)
    if (change.op === 'create') {
      // create 的 patch 就是 serialize() 全量：capture 认 content、其余认 title
      const ok = entity === 'capture' ? typeof patch.content === 'string' : typeof patch.title === 'string'
      if (!ok) return await backfill(entity, id)
      await put(toRow(entity, { ...patch, id } as unknown as Capture | Material | Event, row))
      return true
    }
    if (change.op === 'delete') {
      if (row) await put({ ...row, deleted_at: change.ts ?? nowUtcNaive() })
      return true
    }
    if (row) {
      const next = { ...row.data, ...stripId(patch), id: row.id } as Capture | Material | Event
      // TD-36：历史变更流的 patch.tags 可能是逗号串
      if (entity === 'material' && 'tags' in patch) (next as Material).tags = normalizeTags(patch.tags)
      await put({ ...row, data: next })
      return true
    }
    // update 打不到行：本设备没收到 create 或从未拉过该行，补取单条
    return backfill(entity, id)
  }

  function stripId(patch: Record<string, unknown>): Record<string, unknown> {
    const { id: _id, ...rest } = patch
    return rest
  }

  async function backfill(entity: InfoEntity, id: number): Promise<boolean> {
    try {
      const item =
        entity === 'capture'
          ? await getCapture(id)
          : entity === 'material'
            ? await getMaterial(id)
            : await getEvent(id)
      if (item) await put(toRow(entity, item, byId(entity, id)))
      return true
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status
      if (status === 404) return true
      return false // 网络/5xx：停在这条，游标不推进，下次重拉
    }
  }

  // ── 离线只读查询（谓词对齐服务端；离线时三页读这里）──────────────────
  function active(entity: InfoEntity): CachedInfoRow[] {
    return rows.value.filter((r) => r.entity === entity && !r.deleted_at)
  }

  /** captures/materials：服务端 `ORDER BY id DESC`；离线新建行（负 id）置顶。 */
  function orderDesc(list: CachedInfoRow[]): CachedInfoRow[] {
    return [...list].sort((a, b) => {
      const la = a.id < 0
      const lb = b.id < 0
      if (la !== lb) return la ? -1 : 1
      if (la) {
        const created = ((b.data as Capture).created_at ?? '').localeCompare(
          (a.data as Capture).created_at ?? '',
        )
        return created || a.id - b.id
      }
      return b.id - a.id
    })
  }

  function queryCaptures(
    options: { status?: CaptureStatus | 'all' } = {},
    size = 100,
  ): Capture[] {
    const status = options.status && options.status !== 'all' ? options.status : undefined
    return orderDesc(
      active('capture').filter((r) => !status || (r.data as Capture).status === status),
    )
      .slice(0, size)
      .map((r) => r.data as Capture)
  }

  function queryMaterials(
    options: { kind?: MaterialKind | 'all'; status?: MaterialStatus | 'all' } = {},
    size = 100,
  ): Material[] {
    const kind = options.kind && options.kind !== 'all' ? options.kind : undefined
    const status = options.status && options.status !== 'all' ? options.status : undefined
    return orderDesc(
      active('material').filter(
        (r) =>
          (!kind || (r.data as Material).kind === kind) &&
          (!status || (r.data as Material).status === status),
      ),
    )
      .slice(0, size)
      .map((r) => r.data as Material)
  }

  /** 日视图：与 repo.list_in_window 同谓词
   * `start_at < day_end AND (end_at IS NULL OR end_at > day_start)`，按 start_at 正序。 */
  function queryEvents(date: string): Event[] {
    const [start, end] = localDayBoundsUtc(date)
    if (!start || !end) return []
    return active('event')
      .map((r) => r.data as Event)
      .filter((e) => e.start_at < end && (!e.end_at || e.end_at > start))
      .sort((a, b) => (a.start_at < b.start_at ? -1 : a.start_at > b.start_at ? 1 : a.id - b.id))
  }

  function markPending(ids: number[], refs: string[]) {
    pendingIds.value = ids
    pendingRefs.value = refs
  }

  /** 「待同步」徽章：从 outbox 派生，不在行上存状态位（清理只有一处）。 */
  function isPending(row: Pick<Capture, 'id'> | Pick<Material, 'id'> | Pick<Event, 'id'>): boolean {
    if (row.id < 0) {
      return rows.value.some(
        (r) => r.id === row.id && r.ref_uuid !== null && pendingRefs.value.includes(r.ref_uuid),
      )
    }
    return pendingIds.value.includes(row.id)
  }

  return {
    rows,
    hydrated,
    pendingIds,
    pendingRefs,
    hydrate,
    mirror,
    applyOp,
    applyChange,
    migrateKey,
    byId,
    byRef,
    queryCaptures,
    queryMaterials,
    queryEvents,
    markPending,
    isPending,
  }
})