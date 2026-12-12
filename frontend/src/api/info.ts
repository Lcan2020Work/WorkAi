/**
 * 信息域接口客户端（对齐 `app/api/v1/routers/captures.py` / `materials.py` / `events.py`，M2-B）。
 *
 * 三个会咬人的点：
 * 1. **信封不同**：captures / materials 是 `{data, meta}` + keyset 分页（`meta.total` 在
 *    外层）；events 不过滤时不带 `cursor` —— 它按 `limit` 取整段（单日/单周是有限集合），
 *    `total == 条数`，锚点直接比条数。混用会拿到 undefined。
 * 2. **时间口径**：本域时刻字段是 naive UTC（`created_at` / `start_at` 等），解析过
 *    `asUtcDate`；而 `date` / `date_from` / `date_to` 参数是**本地日历日**字符串。
 * 3. **跨表动作只走 REST**（D-19）：`fileToTask` / `fileToMaterial` 离线会失败并入队成
 *    legacy 重放——服务端协议明确拒绝（`SYNC_OP_UNSUPPORTED`），所以视图里**离线置灰**，
 *    不要把按钮点下去让它去排队。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  Capture,
  CaptureCreatePayload,
  CapturePatchPayload,
  Event,
  EventCreatePayload,
  EventPatchPayload,
  FileCapturePayload,
  Material,
  MaterialCreatePayload,
  MaterialPatchPayload,
  Recurrence,
  RecurrenceCreatePayload,
  RecurrencePatchPayload,
} from '@/types/info'

/** 写请求的幂等键（与 /tasks 同款）：重试不重复建行，设备号由拦截器统一注入。 */
function idem(key?: string) {
  return key ? { headers: { 'Idempotency-Key': key } } : undefined
}

// ── captures ────────────────────────────────────────────────────────────
export interface CaptureQuery {
  status?: string
  kind?: string
  q?: string
  cursor?: string
  size?: number
}

/** 与 `GET /captures` 参数一一对应；首屏 inbox 卡锚点用的就是 `status=pending`。 */
export function listCaptures(params: CaptureQuery = {}): Promise<Paged<Capture>> {
  return client
    .get<ApiEnvelope<Capture[]>>('/captures', { params })
    .then((r) => unwrapList(r.data))
}

export function getCapture(id: number): Promise<Capture | null> {
  return client.get<ApiEnvelope<Capture>>(`/captures/${id}`).then((r) => r.data.data)
}

export function createCapture(
  payload: CaptureCreatePayload,
  idemKey?: string,
): Promise<Capture | null> {
  return client
    .post<ApiEnvelope<Capture>>('/captures', payload, idem(idemKey))
    .then((r) => r.data.data)
}

export function updateCapture(
  id: number,
  patch: CapturePatchPayload,
  idemKey?: string,
): Promise<Capture | null> {
  return client
    .patch<ApiEnvelope<Capture>>(`/captures/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

/** 软删（留墓碑，进 change_log）。 */
export function deleteCapture(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/captures/${id}`, idem(idemKey)).then((r) => r.data)
}

/** 丢弃 = status 单向 → discarded（D-18）；不是 DELETE，保留痕迹。 */
export function discardCapture(id: number, idemKey?: string): Promise<Capture | null> {
  return client
    .post<ApiEnvelope<Capture>>(`/captures/${id}/discard`, null, idem(idemKey))
    .then((r) => r.data.data)
}

/**
 * 转任务（D-19：跨表动作，离线**不可排队**——它会创另一张表的行，
 * 与 outbox 合并语义打架；视图层须在网络不可用时置灰）。
 * 返回 `{capture, task}` 两条（同事务两条 change_log）。
 */
export function fileCaptureToTask(
  id: number,
  payload: FileCapturePayload = {},
  idemKey?: string,
): Promise<{ capture: Capture; task: { id: number; title: string } } | null> {
  return client
    .post<ApiEnvelope<{ capture: Capture; task: { id: number; title: string } }>>(
      `/captures/${id}/file-to-task`,
      payload,
      idem(idemKey),
    )
    .then((r) => r.data.data)
}

/** 转资料：返回 `{capture, material}`。 */
export function fileCaptureToMaterial(
  id: number,
  payload: FileCapturePayload = {},
  idemKey?: string,
): Promise<{ capture: Capture; material: Material } | null> {
  return client
    .post<ApiEnvelope<{ capture: Capture; material: Material }>>(
      `/captures/${id}/file-to-material`,
      payload,
      idem(idemKey),
    )
    .then((r) => r.data.data)
}

// ── materials ───────────────────────────────────────────────────────────
export interface MaterialQuery {
  status?: string
  kind?: string
  q?: string
  cursor?: string
  size?: number
}

export function listMaterials(params: MaterialQuery = {}): Promise<Paged<Material>> {
  return client
    .get<ApiEnvelope<Material[]>>('/materials', { params })
    .then((r) => unwrapList(r.data))
}

export function getMaterial(id: number): Promise<Material | null> {
  return client.get<ApiEnvelope<Material>>(`/materials/${id}`).then((r) => r.data.data)
}

export function createMaterial(
  payload: MaterialCreatePayload,
  idemKey?: string,
): Promise<Material | null> {
  return client
    .post<ApiEnvelope<Material>>('/materials', payload, idem(idemKey))
    .then((r) => r.data.data)
}

/** kind 不可改（D-22）：patch 带 kind 会被服务端 422 MATERIAL_KIND_IMMUTABLE。 */
export function updateMaterial(
  id: number,
  patch: MaterialPatchPayload,
  idemKey?: string,
): Promise<Material | null> {
  return client
    .patch<ApiEnvelope<Material>>(`/materials/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

export function deleteMaterial(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/materials/${id}`, idem(idemKey)).then((r) => r.data)
}

// ── events ──────────────────────────────────────────────────────────────
export interface EventQuery {
  /** 本地日历日 YYYY-MM-DD；跨天事件在相邻两天都出现（服务端展开半开区间）。 */
  date?: string
  date_from?: string
  date_to?: string
  status?: string
  q?: string
  /** 注意是 `limit` 不是 `size`（本接口无游标分页）。 */
  limit?: number
}

/** 时间轴查询：`meta.total == items.length`（服务端无游标），锚点可直接比条数。 */
export function listEvents(params: EventQuery = {}): Promise<Paged<Event>> {
  return client
    .get<ApiEnvelope<Event[]>>('/events', { params })
    .then((r) => unwrapList(r.data))
}

export function getEvent(id: number): Promise<Event | null> {
  return client.get<ApiEnvelope<Event>>(`/events/${id}`).then((r) => r.data.data)
}

export function createEvent(payload: EventCreatePayload, idemKey?: string): Promise<Event | null> {
  return client
    .post<ApiEnvelope<Event>>('/events', payload, idem(idemKey))
    .then((r) => r.data.data)
}

export function updateEvent(
  id: number,
  patch: EventPatchPayload,
  idemKey?: string,
): Promise<Event | null> {
  return client
    .patch<ApiEnvelope<Event>>(`/events/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

export function deleteEvent(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/events/${id}`, idem(idemKey)).then((r) => r.data)
}

// ── recurrences（TD-37：重复规则；不进同步协议，离线置灰）────────────────
export interface RecurrenceQuery {
  q?: string
  cursor?: string
  size?: number
}

/** 系列列表（keyset 分页，与 captures/materials 同信封）。 */
export function listRecurrences(params: RecurrenceQuery = {}): Promise<Paged<Recurrence>> {
  return client
    .get<ApiEnvelope<Recurrence[]>>('/recurrences', { params })
    .then((r) => unwrapList(r.data))
}

export function getRecurrence(id: number): Promise<Recurrence | null> {
  return client.get<ApiEnvelope<Recurrence>>(`/recurrences/${id}`).then((r) => r.data.data)
}

/** 创建规则：服务端立即物化未来 90 天 occurrence（离线置灰，D-19 同口径）。 */
export function createRecurrence(
  payload: RecurrenceCreatePayload,
  idemKey?: string,
): Promise<Recurrence | null> {
  return client
    .post<ApiEnvelope<Recurrence>>('/recurrences', payload, idem(idemKey))
    .then((r) => r.data.data)
}

/** 改系列：未来 planned occurrence 按新规则重建（单条例外会被重置）。 */
export function updateRecurrence(
  id: number,
  patch: RecurrencePatchPayload,
  idemKey?: string,
): Promise<Recurrence | null> {
  return client
    .patch<ApiEnvelope<Recurrence>>(`/recurrences/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

/** 删系列：`future`=只取消今天起的 planned（保留历史）；`all`=连历史一起删。 */
export function deleteRecurrence(
  id: number,
  mode: 'future' | 'all' = 'future',
  idemKey?: string,
): Promise<ApiEnvelope<null>> {
  return client
    .delete<ApiEnvelope<null>>(`/recurrences/${id}`, { params: { mode }, ...(idem(idemKey) ?? {}) })
    .then((r) => r.data)
}