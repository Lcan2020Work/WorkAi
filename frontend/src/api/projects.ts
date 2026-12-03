/**
 * 项目接口客户端（对齐 `app/api/v1/projects.py`，M1 切读路径新建）。
 *
 * ⚠️ **只有读**。刻意不提供 `createProject()` / `updateProject()`：后端 M1 只接了 GET，
 * 理由写在 `projects.py` 文件头（同步协议只认 `entity:'task'`，项目能写就会往
 * `change_log` 塞没人能应用的记录）。要建项目仍然靠任务挂靠时服务端
 * `get_or_create_by_name()` 隐式创建——入口没变，别在这里加个会 405 的函数占位。
 *
 * 两处与「首屏一致性」直接相关的行为：
 * 1. **不分页**：`meta.total` 恒等于返回条数。所以项目卡的 `count == 明细页条数`
 *    可以直接断言；但将来若给 `/projects` 加分页，§八.2 锚点必须改成比 `meta.total`，
 *    否则会把「截断」误判成「不一致」。
 * 2. **`overdue_count` 与待办卡不是同一把尺**（§九 **D-6** 未裁决）：这里用
 *    `COALESCE(due_date, work_date) < today`，待办卡用 `work_date < today`。
 *    两个数字**不保证相等**，UI 上别互相引用、别说「项目里显示 1 条逾期，怎么列表里 4 条」。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type { Project, ProjectStatus } from '@/types/project'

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
