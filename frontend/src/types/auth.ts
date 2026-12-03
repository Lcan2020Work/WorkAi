/**
 * 登录形态类型（对齐 `app/schemas/auth.py` 的 TokenPayload / AuthUserInfo）。
 *
 * 字段保持后端 snake_case 原样、不做驼峰转换：登录响应是唯一的凭据入口，
 * 字段名错一位就是「登录成功但下一个请求 401」这类不报错的静默故障。
 */

/** 后端 AuthUserInfo 原样镜像。 */
export interface AuthUser {
  id: number
  username: string
  display_name: string
  role: string
  must_change_password: boolean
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