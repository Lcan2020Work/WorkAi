/**
 * 项目接口客户端（对齐 `app/api/v1/routers/projects.py`）。
 *
 * M1 只读；**M2-A 起写接口已解锁**（`POST/PATCH/DELETE`，sync 协议认
 * `entity:'project'` 后才允许——否则项目写会往 change_log 塞没人能应用的记录）。
 * 重名 409 `PROJECT_NAME_DUPLICATED`，空名 `PROJECT_NAME_REQUIRED`（服务层判，不静默复用）。
 * 「打开目录」不在此处：`openable` 仍恒 false，Local Bridge 属 M2-C（字段有值 ≠ 按钮可用）。
 *
 * 两处与「首屏一致性」直接相关的行为：
 * 1. **不分页**：`meta.total` 恒等于返回条数。所以项目卡的 `count == 明细页条数`
 *    可以直接断言；但将来若给 `/projects` 加分页，§八.2 锚点必须改成比 `meta.total`，
 *    否则会把「截断」误判成「不一致」。
 * 2. **`overdue_count` 与待办卡不是同一把尺**（§九 **D-6** 已于 2026-12-03 定案：**各自换名，
 *    两个谓词都不动**）：这里用 `COALESCE(due_date, work_date) < today`，待办卡用
 *    `work_date < today`。所以 UI 文案**必须分开**：项目侧写「超期未交付」、待办侧写
 *    「欠账」，两边都不许用「逾期」这种让人以为同一把尺的词，也不得互相引用或对账
 *    （实测同批 8 条：4 vs 1）。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  Project,
  ProjectCreatePayload,
  ProjectPatchPayload,
  ProjectStatus,
} from '@/types/project'

/** 写请求的幂等键（与 /tasks 同款）。 */
function idem(key?: string) {
  return key ? { headers: { 'Idempotency-Key': key } } : undefined
}

export interface ProjectQuery {
  /** 精确等于：active / paused / archived。给了它，`include_archived` 就被取代。 */
  status?: ProjectStatus
  /** 未给 `status` 时是否把 archived 一起带出来（默认排掉）。 */
  include_archived?: boolean
  /** `updated_at DESC`，首屏「最近在推的项目」卡用的口径。 */
  recent_first?: boolean
  /** 默认 true。传 false 时每项 `stats` 为 **null**（不是 `{}`），省掉 N 次聚合查询。 */
  with_stats?: boolean
}

/** 项目列表。返回的 `total` 就是条数（后端无分页）。 */
export function listProjects(params: ProjectQuery = {}): Promise<Paged<Project>> {
  return client.get<ApiEnvelope<Project[]>>('/projects', { params }).then((r) => unwrapList(r.data))
}

/**
 * 单个项目。不存在与不属于当前 owner 合并成同一个 404（`PROJECT_NOT_FOUND`），
 * 所以这里拿到 `null` 只代表「取不到」，推不出「这一行不存在」。
 */
export function getProject(id: number, withStats = true): Promise<Project | null> {
  return client
    .get<ApiEnvelope<Project>>(`/projects/${id}`, { params: { with_stats: withStats } })
    .then((r) => r.data.data)
}

// ── 写接口（M2-A）──────────────────────────────────────────────────────
/** 新建项目：重名 409 `PROJECT_NAME_DUPLICATED`（不静默复用已存在的项目）。 */
export function createProject(
  payload: ProjectCreatePayload,
  idemKey?: string,
): Promise<Project | null> {
  return client
    .post<ApiEnvelope<Project>>('/projects', payload, idem(idemKey))
    .then((r) => r.data.data)
}

/** 部分更新；`base_version` 不符 → 409。 */
export function updateProject(
  id: number,
  patch: ProjectPatchPayload,
  idemKey?: string,
): Promise<Project | null> {
  return client
    .patch<ApiEnvelope<Project>>(`/projects/${id}`, patch, idem(idemKey))
    .then((r) => r.data.data)
}

/** 软删（status → archived，墓碑进 change_log）；任务归属由 FK SET NULL 解除。 */
export function deleteProject(id: number, idemKey?: string): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/projects/${id}`, idem(idemKey)).then((r) => r.data)
}
