import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import client, { BACKEND_EVENT, getDeviceId, setDeviceId } from '@/api/client'
import { fetchChanges, fetchConflicts, fetchSyncState, pushOps } from '@/api/sync'
import { useToastStore } from '@/stores/toast'
import type { ConflictItem, OpResult, OutboxOp, PushOp, SyncEntity, SyncOpKind } from '@/types/sync'
import * as idb from '@/utils/idb'

/**
 * 离线 outbox（ADR-004 / DOMAIN-MODEL §五）。
 *
 * 与旧实现的根本差别：旧版记「发过哪个 HTTP 请求」并在 4xx 时直接丢弃，
 * 等于把用户的离线操作扔进黑洞；新版记「做过哪些操作」，服务端逐条幂等应用，
 * 冲突/失败一律留在队列里等人处理——**任何情况下都不静默丢数据**（需求 13、14）。
 */

const RETRY_INTERVAL = 20_000
const BACKOFF_MAX = 10 * 60_000
const BATCH_LIMIT = 100

interface TaskPathMatch {
  id?: number
  action?: 'restore' | 'focus' | 'timer_start' | 'timer_stop' | 'subtasks'
  subtaskId?: number
}

/** 解析 /tasks、/tasks/{id}、/tasks/{id}/restore|focus|timer/start|timer/stop|subtasks[/{sid}]。 */
function parseTaskPath(url: string): TaskPathMatch | null {
  const path = url.split('?')[0]
  const m =
    /^\/tasks(?:\/(\d+))?(?:\/(restore|focus|timer\/start|timer\/stop|subtasks(?:\/(\d+))?))?\/?$/.exec(
      path,
    )
  if (!m) return null
  const action = m[2]?.startsWith('subtasks')
    ? 'subtasks'
    : (m[2]?.replace('/', '_') as TaskPathMatch['action'])
  return {
    id: m[1] ? Number(m[1]) : undefined,
    action,
    subtaskId: m[3] ? Number(m[3]) : undefined,
  }
}

/** D-9：计时 op 入队时捕获客户端当前时刻（naive UTC，ADR-011），重放不用服务器时间——
 * 否则离线计时的起始/结束时间系统性错。在线请求不带 at，由服务端取当前时刻。 */
function nowUtcNaive(): string {
  return new Date().toISOString().slice(0, 19)
}

function minutesFrom(url: string, data: unknown): number | undefined {
  const query = url.split('?')[1]
  const fromQuery = query ? new URLSearchParams(query).get('minutes') : null
  const fromBody = (data as { minutes?: unknown } | null)?.minutes
  const raw = fromQuery ?? fromBody
  const value = Number(raw)
  return Number.isFinite(value) && value > 0 ? value : undefined
}

function summarize(
  op: SyncEntity,
  kind: SyncOpKind,
  data: unknown,
  entityId?: number | null,
): string {
  const title = (data as { title?: unknown } | null)?.title
  const subtaskId = (data as { subtask_id?: unknown } | null)?.subtask_id
  const label =
    typeof title === 'string' && title.trim()
      ? `「${title.trim().slice(0, 20)}」`
      : entityId
        ? `#${entityId}`
        : ''
  const subLabel = typeof subtaskId === 'number' ? ` #${subtaskId}` : label
  if (op === 'unknown') return `旧接口 ${kind}`
  return {
    create: `新建${label}`,
    update: `更新${label}`,
    delete: `删除${label}`,
    restore: `恢复${label}`,
    focus: `专注工时${label}`,
    timer_start: `开始计时${label}`,
    timer_stop: `停止计时${label}`,
    subtask_add: `加子任务${label}`,
    subtask_update: `改子任务${subLabel}`,
    subtask_delete: `删子任务${subLabel}`,
  }[kind]
}

/** HTTP 调用 → 变更集条目；无法协议化的（B5 后只剩 /templates）保留原请求形状。 */
function opFromRequest(method: string, url: string, data: unknown): OutboxOp {
  const m = method.toLowerCase()
  const task = parseTaskPath(url)
  const body = (data && typeof data === 'object' ? data : {}) as Record<string, unknown>
  const base = { state: 'pending' as const, attempts: 0, ts: Date.now() }

  if (task) {
    const kind: SyncOpKind =
      task.subtaskId != null
        ? m === 'delete'
          ? 'subtask_delete'
          : 'subtask_update'
        : task.action === 'timer_start'
          ? 'timer_start'
          : task.action === 'timer_stop'
            ? 'timer_stop'
            : task.action === 'subtasks' && m === 'post'
              ? 'subtask_add'
              : m === 'delete'
                ? 'delete'
                : m === 'patch' || m === 'put'
                  ? 'update'
                  : task.action === 'focus'
                    ? 'focus'
                    : task.action === 'restore'
                      ? 'restore'
                      : 'create'
    const payload = { ...body }
    delete payload.minutes
    // 五新 op 的 payload 形状照后端 _dispatch（§四.11）：计时带入队捕获的 at，
    // 子任务 update/delete 把路径里的 sid 搬进 payload.subtask_id。
    let opPayload: Record<string, unknown> | null = null
    if (kind === 'create' || kind === 'update') opPayload = payload
    else if (kind === 'timer_start' || kind === 'timer_stop')
      opPayload = { at: typeof body.at === 'string' ? body.at : nowUtcNaive() }
    else if (kind === 'subtask_add') opPayload = { title: body.title }
    else if (kind === 'subtask_update') opPayload = { subtask_id: task.subtaskId, ...payload }
    else if (kind === 'subtask_delete') opPayload = { subtask_id: task.subtaskId }
    const op: OutboxOp = {
      ...base,
      client_op_id: idb.newId(),
      entity: 'task',
      op: kind,
      entity_id: task.id ?? null,
      ref_uuid: kind === 'create' ? idb.newId() : null,
      base_version: typeof payload.base_version === 'number' ? payload.base_version : null,
      payload: opPayload,
      minutes: kind === 'focus' ? (minutesFrom(url, data) ?? null) : null,
      kind: (body.kind as string | undefined) ?? null,
      summary: summarize('task', kind, data, task.id ?? null),
    }
    if (op.base_version !== null && op.payload) delete op.payload.base_version
    return op
  }

  return {
    ...base,
    client_op_id: idb.newId(),
    entity: 'unknown',
    op: m === 'delete' ? 'delete' : m === 'post' ? 'create' : 'update',
    legacy: { method, url, data },
    summary: `${method.toUpperCase()} ${url}`,
  }
}

function toPushOp(op: OutboxOp): PushOp {
  return {
    client_op_id: op.client_op_id,
    entity: 'task',
    op: op.op,
    entity_id: op.entity_id ?? null,
    ref_uuid: op.ref_uuid ?? null,
    client_uuid: op.op === 'create' ? (op.ref_uuid ?? undefined) : null,
    base_version: op.base_version ?? null,
    payload: op.payload ?? null,
    minutes: op.minutes ?? null,
    kind: op.kind ?? null,
  }
}

export const useOfflineStore = defineStore('offline', () => {
  const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)
  /** 后端真实存活（拦截器广播）：null=尚未探测；与 online（网卡）是两个维度 */
  const backendUp = ref<boolean | null>(null)
  const ops = ref<OutboxOp[]>([])
  const conflicts = ref<ConflictItem[]>([])
  const syncing = ref(false)
  const lastSyncAt = ref<number | null>(null)
  const lastError = ref<string | null>(null)
  const localCursor = ref(0)
  const serverCursor = ref(0)
  const remoteChanges = ref(0)

  let timer = 0
  let streak = 0
  let nextRetryAt = 0

  const pendingOps = computed(() =>
    ops.value.filter((o) => o.state === 'pending' || o.state === 'inflight'),
  )
  const failedOps = computed(() => ops.value.filter((o) => o.state === 'failed'))
  const conflictOps = computed(() => ops.value.filter((o) => o.state === 'conflict'))
  const pending = computed(() => pendingOps.value.length)
  const needsAttention = computed(
    () => failedOps.value.length + conflictOps.value.length + conflicts.value.length,
  )
  const behind = computed(() => Math.max(0, serverCursor.value - localCursor.value))

  async function reload() {
    ops.value = await idb.opsAll()
  }

  async function loadDeviceId() {
    let id = await idb.metaGet<string>('deviceId')
    if (!id) {
      id = idb.newId()
      await idb.metaSet('deviceId', id)
    }
    setDeviceId(id)
    localCursor.value = (await idb.metaGet<number>('cursor')) ?? 0
    lastSyncAt.value = (await idb.metaGet<number>('lastSyncAt')) ?? null
  }

  async function enqueueRequest(method: string, url: string, data?: unknown) {
    const op = opFromRequest(method, url, data)
    await idb.opsAdd(op)
    ops.value = [...ops.value, op]
    void flush()
  }

  /** 业务代码显式入队（M1 起 optimistic 写入走这条，不再依赖拦截器兜底）。 */
  async function enqueueOp(partial: Omit<OutboxOp, 'client_op_id' | 'state' | 'attempts' | 'ts'>) {
    const op: OutboxOp = {
      ...partial,
      client_op_id: idb.newId(),
      state: 'pending',
      attempts: 0,
      ts: Date.now(),
    }
    await idb.opsAdd(op)
    ops.value = [...ops.value, op]
    void flush()
    return op
  }

  /** 单批结果落状态：applied/duplicate 出队，conflict/failed 留在面板里。 */
  async function settle(op: OutboxOp, result: OpResult) {
    if (result.status === 'applied' || result.status === 'duplicate') {
      await idb.opsRemove(op.client_op_id)
      ops.value = ops.value.filter((o) => o.client_op_id !== op.client_op_id)
      if (op.op === 'create' && result.entity_id && op.ref_uuid) {
        // 离线新建的本地引用回填服务端 id，后续编辑不用再造一条
        const dependents = ops.value.filter(
          (o) => !o.entity_id && o.ref_uuid && o.ref_uuid === op.ref_uuid,
        )
        for (const dep of dependents) {
          await idb.opsPut({ ...dep, entity_id: result.entity_id })
        }
        ops.value = ops.value.map((o) =>
          !o.entity_id && o.ref_uuid === op.ref_uuid
            ? { ...o, entity_id: result.entity_id ?? null }
            : o,
        )
      }
      return true
    }
    const next: OutboxOp = {
      ...op,
      state: result.status === 'conflict' ? 'conflict' : 'failed',
      entity_id: result.entity_id ?? op.entity_id ?? null,
      last_error: result.error?.message ?? '服务端拒绝',
      updated_at: Date.now(),
    }
    await idb.opsPut(next)
    ops.value = ops.value.map((o) => (o.client_op_id === op.client_op_id ? next : o))
    return false
  }

  async function pushTaskOps(items: OutboxOp[]): Promise<boolean> {
    const res = await pushOps(items.map(toPushOp), getDeviceId())
    const byId = new Map(res.results.map((r) => [r.client_op_id, r]))
    for (const op of items) {
      const result = byId.get(op.client_op_id)
      if (!result) {
        await idb.opsPatch(op.client_op_id, {
          state: 'failed',
          last_error: '服务端未返回该条结果',
          attempts: op.attempts + 1,
        })
        continue
      }
      await settle(op, result)
    }
    serverCursor.value = res.server_cursor ?? serverCursor.value
    lastError.value = res.failures ? `${res.failures} 条操作未生效，需在同步面板处理` : null
    return true
  }

  /** 旧接口条目：仍按原请求重放，但 4xx 不再丢弃，改为标失败让人处理。 */
  async function replayLegacy(op: OutboxOp): Promise<'done' | 'parked' | 'halt'> {
    const legacy = op.legacy
    if (!legacy) return 'parked'
    try {
      await client.request({
        method: legacy.method as 'post',
        url: legacy.url,
        data: legacy.data,
        __noQueue: true,
      })
      await idb.opsRemove(op.client_op_id)
      ops.value = ops.value.filter((o) => o.client_op_id !== op.client_op_id)
      return 'done'
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status
      if (!status) return 'halt' // 仍是网络问题：别把后面的条目一起烧掉
      await idb.opsPut({
        ...op,
        state: 'failed',
        attempts: op.attempts + 1,
        last_error: `HTTP ${status}：${(err as Error).message}`,
        updated_at: Date.now(),
      })
      ops.value = ops.value.map((o) =>
        o.client_op_id === op.client_op_id ? { ...o, state: 'failed' as const } : o,
      )
      return 'parked'
    }
  }

  async function flush(force = false) {
    // force：人在面板里点了「立即同步 / 重试」，退避计时不能把它拦在门外
    if (syncing.value || !online.value || (!force && Date.now() < nextRetryAt)) return
    syncing.value = true
    let halted = false
    try {
      await reload()
      for (;;) {
        const queue = ops.value.filter((o) => o.state === 'pending')
        if (!queue.length) break
        const batch = queue.slice(0, BATCH_LIMIT)
        const taskOps = batch.filter((o) => o.entity !== 'unknown' && !o.legacy)
        const legacyOps = batch.filter((o) => o.entity === 'unknown' || Boolean(o.legacy))
        if (taskOps.length) {
          try {
            await pushTaskOps(taskOps)
          } catch (err) {
            lastError.value = (err as Error).message
            halted = true
            break
          }
        }
        for (const op of legacyOps) {
          const outcome = await replayLegacy(op)
          if (outcome === 'halt') {
            halted = true
            break
          }
        }
        if (halted) break
      }
      if (!halted) {
        await refreshState()
        streak = 0
        if (!pendingOps.value.length) {
          lastSyncAt.value = Date.now()
          await idb.metaSet('lastSyncAt', lastSyncAt.value)
        }
      } else {
        // 退避重试：网络断了就连环失败也不要把 CPU 和电量烧在重试上
        streak += 1
        const backoff = Math.min(RETRY_INTERVAL * 2 ** (streak - 1), BACKOFF_MAX)
        nextRetryAt = Date.now() + backoff
      }
    } catch {
      /* IndexedDB 异常时静默，等下次重试；数据仍在本地库里 */
    } finally {
      syncing.value = false
      await reload()
    }
  }

  /** 拉服务端游标与待处理冲突；顺带增量拉一次变更流（缓存落地在 M1）。 */
  async function refreshState() {
    if (!online.value) return
    try {
      const state = await fetchSyncState()
      serverCursor.value = state.server_cursor
      const summary = await fetchConflicts()
      conflicts.value = summary.items
      if (state.server_cursor > localCursor.value) {
        // 只算差距，**不推进游标**：此刻变更内容没有落地成任何本地状态，
        // 推进游标等于把这批变更对本设备永久划掉（本次只拉 200 条，剩下的再也取不回）。
        // M1 做本地实体缓存时，改成「逐条应用成功 → 才 metaSet('cursor', next_cursor)」。
        const pulled = await fetchChanges(localCursor.value, 200)
        remoteChanges.value = pulled.changes.length
      }
    } catch (err) {
      lastError.value = (err as Error).message
    }
  }

  /** 人工处理：失败条目重新排队。 */
  async function retry(op: OutboxOp) {
    await idb.opsPut({ ...op, state: 'pending', last_error: null, updated_at: Date.now() })
    await reload()
    nextRetryAt = 0
    void flush(true)
  }

  /** 人工处理：冲突时以本地为准（去掉乐观锁基线强推）。 */
  async function forceLocal(op: OutboxOp) {
    await idb.opsPut({
      ...op,
      state: 'pending',
      base_version: null,
      last_error: null,
      updated_at: Date.now(),
    })
    await reload()
    nextRetryAt = 0
    void flush(true)
  }

  /** 人工处理：冲突时接受服务端版本，丢弃本地这条改动（必须由人点，代码不能自动做）。 */
  async function acceptRemote(op: OutboxOp) {
    await idb.opsRemove(op.client_op_id)
    await reload()
    useToastStore().push('已按服务端版本处理该条冲突', 'info')
  }

  /** 明确丢弃：只允许用户主动点，绝不能是代码在 4xx 时自作主张。 */
  async function drop(op: OutboxOp) {
    await idb.opsRemove(op.client_op_id)
    await reload()
  }

  function onBackend(e: Event) {
    backendUp.value = Boolean((e as CustomEvent<{ up: boolean }>).detail?.up)
  }

  function init() {
    void loadDeviceId().then(() => reload())
    window.addEventListener(BACKEND_EVENT, onBackend)
    window.addEventListener('online', () => {
      online.value = true
      nextRetryAt = 0
      void flush()
    })
    window.addEventListener('offline', () => {
      online.value = false
    })
    timer = window.setInterval(() => {
      if (online.value && (pendingOps.value.length || Date.now() >= nextRetryAt)) void flush()
    }, RETRY_INTERVAL)
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') void refreshState()
    })
    void refreshState()
  }

  function destroy() {
    window.clearInterval(timer)
    window.removeEventListener(BACKEND_EVENT, onBackend)
  }

  return {
    online,
    backendUp,
    ops,
    conflicts,
    syncing,
    pending,
    pendingOps,
    failedOps,
    conflictOps,
    needsAttention,
    lastSyncAt,
    lastError,
    localCursor,
    serverCursor,
    remoteChanges,
    behind,
    enqueueRequest,
    enqueueOp,
    flush,
    refreshState,
    retry,
    forceLocal,
    acceptRemote,
    drop,
    init,
    destroy,
    reload,
  }
})
