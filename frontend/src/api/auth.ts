/**
 * 登录 / 刷新 / 改密 / 登出 / 开关探测（对齐 `app/api/v1/auth.py`）。
 *
 * 全部标记 `__noQueue`：凭据请求进离线队列毫无意义（密码不能「联网后补传」），
 * 且 401 绝不能触发「入队 + 自动重放」的语义。
 *
 * 刷新请求也走本模块：拦截器对 `/auth/*` 的 401 不重试，不会递归。
 */
import client from './client'
import type { AuthModeInfo, ChangePasswordResult, TokenPayload } from '@/types/auth'

/** 与 sync.ts 同款：新接口统一 ApiResponse 信封，拆一层 data。 */
interface Envelope<T> {
  data: T
}

/** 设备名落 refresh_tokens.device_name（权限矩阵 §2.1），截断到后端 120 上限。 */
export function deviceName(): string {
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : 'Web'
  return ua.slice(0, 120)
}

export function fetchAuthMode(): Promise<AuthModeInfo> {
  return client
    .get<Envelope<AuthModeInfo>>('/auth/mode', { __noQueue: true })
    .then((r) => r.data.data)
}

export function login(username: string, password: string): Promise<TokenPayload> {
  return client
    .post<Envelope<TokenPayload>>(
      '/auth/login',
      { username, password, device_name: deviceName() },
      { __noQueue: true },
    )
    .then((r) => r.data.data)
}

export function refreshTokens(refreshToken: string): Promise<TokenPayload> {
  return client
    .post<Envelope<TokenPayload>>(
      '/auth/refresh',
      { refresh_token: refreshToken },
      { __noQueue: true },
    )
    .then((r) => r.data.data)
}

export function changePassword(
  oldPassword: string,
  newPassword: string,
): Promise<ChangePasswordResult> {
  return client
    .post<Envelope<ChangePasswordResult>>(
      '/auth/change-password',
      { old_password: oldPassword, new_password: newPassword },
      // 必须带 Bearer：后端 authenticate 依赖据此识别身份；拦截器对 /auth/change-password 不豁免
      { __noQueue: true },
    )
    .then((r) => r.data.data)
}

export function logout(refreshToken: string): Promise<void> {
  return client
    .post<Envelope<Record<string, unknown>>>(
      '/auth/logout',
      { refresh_token: refreshToken },
      { __noQueue: true },
    )
    .then(() => undefined)
}
