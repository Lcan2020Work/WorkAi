/**
 * 登录会话的本地持久化（纯 localStorage，不依赖 pinia / axios）。
 *
 * 为什么单独一层：`client.ts` 的 401 单飞刷新与 `stores/auth.ts` 的响应式状态
 * 都要读写同一份会话。若让 client 直接 import store，会形成
 * client → store/auth → api/auth → client 的循环依赖（拦截器首个请求时 TDZ 崩）。
 * 这里只做「读 / 写 / 清 / 订阅」，两边都可以安全引用。
 *
 * SECURITY §四 红线：退出登录只清令牌与界面缓存，绝不删除 SQLite / IndexedDB。
 */
import type { AuthSession } from '@/types/auth'

const SESSION_KEY = 'workai:auth:session'
const MODE_KEY = 'workai:auth:mode'

type Listener = (session: AuthSession | null) => void
const listeners = new Set<Listener>()

function emit(session: AuthSession | null) {
  for (const fn of listeners) fn(session)
}

export function loadSession(): AuthSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<AuthSession> | null
    if (!parsed?.accessToken || !parsed?.refreshToken || !parsed?.user) return null
    return parsed as AuthSession
  } catch {
    // 手工改坏 / 旧格式：当作未登录，不阻塞启动
    return null
  }
}

export function saveSession(session: AuthSession): void {
  localStorage.setItem(SESSION_KEY, JSON.stringify(session))
  emit(session)
}

export function clearSession(): void {
  localStorage.removeItem(SESSION_KEY)
  emit(null)
}

export function getAccessToken(): string {
  return loadSession()?.accessToken ?? ''
}

/** 登录开关缓存：仅探测成功才写入；用于离线时的降级判断。 */
export function readCachedMode(): boolean | null {
  const v = localStorage.getItem(MODE_KEY)
  return v === null ? null : v === 'true'
}

export function cacheMode(enabled: boolean): void {
  localStorage.setItem(MODE_KEY, String(enabled))
}

/** 订阅会话变化（store 用来同步响应式状态）；返回退订函数。 */
export function subscribeSession(fn: Listener): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}
