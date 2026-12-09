/**
 * 登录形态类型（对齐 `app/schemas/auth.py` 的 TokenPayload / AuthUserInfo）。
 *
 * 字段保持后端 snake_case 原样、不做驼峰转换：登录响应是唯一的凭据入口，
 * 字段名错一位就是「登录成功但下一个请求 401」这类不报错的静默故障。
 */

import type { Preferences } from './me'

/** 后端 AuthUserInfo 原样镜像（M4b-E：登录即带偏好，前端据此直达默认首屏）。 */
export interface AuthUser {
  id: number
  username: string
  display_name: string
  role: string
  must_change_password: boolean
  /** users.ext 三键白名单（后端 normalize 后总是齐全；老会话可缺省）。 */
  preferences?: Preferences
  /** 角色权限点原样集（后端 ROLE_PERMISSIONS，含 `x:*` 通配；老会话可缺省）。 */
  permissions?: string[]
}

/** 登录 / 刷新响应（TokenPayload）。 */
export interface TokenPayload {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: AuthUser
}

/** GET /auth/mode 的响应体。 */
export interface AuthModeInfo {
  auth_enabled: boolean
}

/** GET /setup/status 的响应体（§2.4 首位超管引导探测）。 */
export interface SetupStatus {
  auth_enabled: boolean
  needs_bootstrap: boolean
}

/** POST /setup/superadmin 的请求体：密码由本人设定（非临时口令流程）。 */
export interface BootstrapRequest {
  username: string
  password: string
  display_name?: string
}

/** POST /admin/adopt-local-data 的响应体（§2.4 第 2 步，幂等动作）。 */
export interface AdoptLocalResult {
  local_user_id: number | null
  moved: number
  tables: Record<string, number>
}

/** 改密结果：成功后必须重新登录（ver 变化使旧 access 立即失效）。 */
export interface ChangePasswordResult {
  changed: boolean
  relogin_required: boolean
}

/** 本地持久化的会话形状（localStorage `workai:auth:session`）。 */
export interface AuthSession {
  accessToken: string
  refreshToken: string
  user: AuthUser
}

/** TokenPayload → 本地会话（统一一次，避免登录/刷新两处各拼一份）。 */
export function toSession(payload: TokenPayload): AuthSession {
  return {
    accessToken: payload.access_token,
    refreshToken: payload.refresh_token,
    user: payload.user,
  }
}
