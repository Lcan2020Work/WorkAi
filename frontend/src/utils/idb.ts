/**
 * 极简 IndexedDB 封装（零依赖）：离线 outbox 操作流 + 本地元数据。
 *
 * v1 只有一个 `queue`（存 HTTP 请求原样），v2 换成 `ops`（存变更集）+ `meta`（游标/设备号）。
 * 升级时把旧 queue 条目无损搬进 ops（保留 legacy 字段以原样重放），搬完删掉旧 store ——
 * 升级本身就是一次数据迁移，绝不能让老用户升级后离线数据凭空消失（需求 13）。
 */
import type { OutboxOp } from '@/types/sync'

interface LegacyItem {
  seq?: number
  method: string
  url: string
  data?: unknown
  ts: number
}

const DB_NAME = 'workai-offline'
const DB_VERSION = 2
const STORE_OPS = 'ops'
const STORE_META = 'meta'
const STORE_QUEUE = 'queue'

let dbPromise: Promise<IDBDatabase> | null = null

function uuid(): string {
  const c = globalThis.crypto
  if (c && typeof c.randomUUID === 'function') return c.randomUUID()
  // Capacitor WebView / 旧浏览器可能没有 randomUUID
  return `op-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

/** 旧队列条目 → outbox 条目：语义无法完整翻译，但数据必须一条不丢。 */
function legacyItemToOp(item: LegacyItem): OutboxOp {
  return {
    client_op_id: uuid(),
    entity: 'unknown',
    op: item.method === 'delete' ? 'delete' : item.method === 'post' ? 'create' : 'update',
    legacy: { method: item.method, url: item.url, data: item.data },
    summary: `${item.method.toUpperCase()} ${item.url}`,
    state: 'pending',
    attempts: 0,
    ts: item.ts || Date.now(),
  }
}

function openDb(): Promise<IDBDatabase> {
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        const tx = req.transaction
        if (!db.objectStoreNames.contains(STORE_OPS)) {
          db.createObjectStore(STORE_OPS, { keyPath: 'client_op_id' }).createIndex(
            'by_state',
            'state',
          )
        }
        if (!db.objectStoreNames.contains(STORE_META)) {
          db.createObjectStore(STORE_META, { keyPath: 'key' })
        }
        if (tx && db.objectStoreNames.contains(STORE_QUEUE)) {
          const cursorReq = tx.objectStore(STORE_QUEUE).openCursor()
          cursorReq.onsuccess = () => {
            const cursor = cursorReq.result
            if (!cursor) {
              // 迁移完成后移除旧 store，避免每次开库重搬
              if (db.objectStoreNames.contains(STORE_QUEUE)) db.deleteObjectStore(STORE_QUEUE)
              return
            }
            tx.objectStore(STORE_OPS).put(legacyItemToOp(cursor.value as LegacyItem))
            cursor.delete()
            cursor.continue()
          }
        }
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => reject(req.error)
      req.onblocked = () => reject(new Error('IndexedDB 被其它标签页占用，无法升级'))
    })
  }
  return dbPromise
}

function tx(
  store: string,
  mode: IDBTransactionMode,
): Promise<{ store: IDBObjectStore; done: Promise<void> }> {
  return openDb().then((db) => {
    const t = db.transaction(store, mode)
    return {
      store: t.objectStore(store),
      done: new Promise<void>((res, rej) => {
        t.oncomplete = () => res()
        t.onerror = () => rej(t.error)
        t.onabort = () => rej(t.error)
      }),
    }
  })
}

// ---------------- ops ----------------

export async function opsAll(): Promise<OutboxOp[]> {
  const { store, done } = await tx(STORE_OPS, 'readonly')
  const req = store.getAll()
  const items = await new Promise<OutboxOp[]>((res, rej) => {
    req.onsuccess = () => res((req.result as OutboxOp[]) ?? [])
    req.onerror = () => rej(req.error)
  })
  await done
  return items.sort((a, b) => a.ts - b.ts)
}

export async function opsPut(op: OutboxOp): Promise<void> {
  const { store, done } = await tx(STORE_OPS, 'readwrite')
  store.put(op)
  await done
}

export async function opsAdd(op: OutboxOp): Promise<void> {
  const existing = await opsGet(op.client_op_id)
  if (existing) return opsPut({ ...existing, ...op })
  const { store, done } = await tx(STORE_OPS, 'readwrite')
  store.put(op)
  await done
}

export async function opsGet(clientOpId: string): Promise<OutboxOp | undefined> {
  const { store, done } = await tx(STORE_OPS, 'readonly')
  const req = store.get(clientOpId)
  const value = await new Promise<OutboxOp | undefined>((res, rej) => {
    req.onsuccess = () => res((req.result as OutboxOp) ?? undefined)
    req.onerror = () => rej(req.error)
  })
  await done
  return value
}

/** 读改写放在一个事务里，避免并发 flush 时把别的字段覆盖掉。 */
export async function opsPatch(clientOpId: string, patch: Partial<OutboxOp>): Promise<void> {
  const { store, done } = await tx(STORE_OPS, 'readwrite')
  const req = store.get(clientOpId)
  await new Promise<void>((res, rej) => {
    req.onsuccess = () => {
      const current = req.result as OutboxOp | undefined
      if (current) store.put({ ...current, ...patch, updated_at: Date.now() })
      res()
    }
    req.onerror = () => rej(req.error)
  })
  await done
}

export async function opsRemove(clientOpId: string): Promise<void> {
  const { store, done } = await tx(STORE_OPS, 'readwrite')
  store.delete(clientOpId)
  await done
}

export async function opsCount(): Promise<number> {
  const { store, done } = await tx(STORE_OPS, 'readonly')
  const req = store.count()
  const value = await new Promise<number>((res, rej) => {
    req.onsuccess = () => res(req.result)
    req.onerror = () => rej(req.error)
  })
  await done
  return value
}

// ---------------- meta ----------------

export async function metaGet<T = unknown>(key: string): Promise<T | undefined> {
  const { store, done } = await tx(STORE_META, 'readonly')
  const req = store.get(key)
  const value = await new Promise<{ key: string; value: T } | undefined>((res, rej) => {
    req.onsuccess = () => res(req.result as { key: string; value: T } | undefined)
    req.onerror = () => rej(req.error)
  })
  await done
  return value?.value
}

export async function metaSet(key: string, value: unknown): Promise<void> {
  const { store, done } = await tx(STORE_META, 'readwrite')
  store.put({ key, value })
  await done
}

/** 退出登录 / 清缓存时的兜底：只清 outbox，绝不动本地数据副本（SECURITY §四）。 */
export async function opsClear(): Promise<void> {
  const { store, done } = await tx(STORE_OPS, 'readwrite')
  store.clear()
  await done
}

export { uuid as newId }
