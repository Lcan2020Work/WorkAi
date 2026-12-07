/**
 * 文件桥后端副本客户端（对齐 `app/api/v1/routers/files.py`，M2-C）。
 *
 * 全部标记 `__noQueue`，三条理由：
 * 1. 登记/移除是**两段写**（LOCAL-BRIDGE §三）：主进程副本 + 后端副本事务性完成，
 *    离线排队会让两处永久分叉——低频操作要求后端在线；
 * 2. 索引提交的 final diff 依赖 `scan_started_at`，离线重放会在错误的时间点执行
 *    「删除本轮未出现的行」——派生数据虽可重建，但不能赌；
 * 3. 审计上报本身就是 best-effort（§八），失败静默，排队毫无意义。
 */
import client from './client'
import { unwrapList, type ApiEnvelope, type Paged } from '@/types/api'
import type {
  FileAuditPayload,
  FileIndexPayload,
  FileIndexResult,
  FileRoot,
  FileRootRegisterPayload,
} from '@/types/files'

const NO_QUEUE = { __noQueue: true } as const

export function listFileRoots(): Promise<Paged<FileRoot>> {
  return client
    .get<ApiEnvelope<FileRoot[]>>('/files/roots', NO_QUEUE)
    .then((r) => unwrapList(r.data))
}

/** 登记同步（幂等：同路径重复登记返回现有行）。 */
export function registerFileRoot(payload: FileRootRegisterPayload): Promise<FileRoot | null> {
  return client
    .post<ApiEnvelope<FileRoot>>('/files/roots', payload, NO_QUEUE)
    .then((r) => r.data.data)
}

/** 移除根副本：服务端级联索引清理 + 资料归档（同事务）。 */
export function deleteFileRoot(id: number): Promise<ApiEnvelope<null>> {
  return client.delete<ApiEnvelope<null>>(`/files/roots/${id}`, NO_QUEUE).then((r) => r.data)
}

export function submitFileIndex(payload: FileIndexPayload): Promise<FileIndexResult | null> {
  return client
    .post<ApiEnvelope<FileIndexResult>>('/files/index', payload, NO_QUEUE)
    .then((r) => r.data.data)
}

/** 审计上报（§八）：best-effort，调用方 catch-all——写失败不阻塞操作。 */
export function reportFileAudit(payload: FileAuditPayload): Promise<void> {
  return client
    .post<ApiEnvelope<unknown>>('/files/audit', payload, NO_QUEUE)
    .then(() => undefined)
}