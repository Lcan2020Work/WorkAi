/**
 * 首位超级管理员引导（对齐 `app/api/v1/setup.py`，权限矩阵 §2.4）。
 *
 * 引导发生在「还没有任何可登录账号」时：不挂 Bearer，401 也不能触发
 * 刷新重放（与 /auth/* 同属凭据通道，见 client.ts 的 credentialRoute）。
 * 接管历史数据走既有的幂等端点，不另造迁移接口。
 */
import client from './client'
import { deviceName } from './auth'
import type {
  AdoptLocalResult,
  BootstrapRequest,
  SetupStatus,
  TokenPayload,
} from '@/types/auth'

/** 与 sync.ts 同款：新接口统一 ApiResponse 信封，拆一层 data。 */
interface Envelope<T> {
  data: T
}

export function fetchSetupStatus(): Promise<SetupStatus> {
  return client
    .get<Envelope<SetupStatus>>('/setup/status', { __noQueue: true })
    .then((r) => r.data.data)
}

export function bootstrapSuperadmin(payload: BootstrapRequest): Promise<TokenPayload> {
  return client
    .post<Envelope<TokenPayload>>(
      '/setup/superadmin',
      { ...payload, device_name: deviceName() },
      { __noQueue: true },
    )
    .then((r) => r.data.data)
}

/** §2.4 第 2 步：接管 local 历史数据（幂等，创建后询问「是」时调用）。 */
export function adoptLocalData(): Promise<AdoptLocalResult> {
  return client
    .post<Envelope<AdoptLocalResult>>('/admin/adopt-local-data', {}, { __noQueue: true })
    .then((r) => r.data.data)
}