import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { fetchAuthMode, login as loginApi, logout as logoutApi } from '@/api/auth'
import {
  cacheMode,
  clearSession,
  loadSession,
  saveSession,
  subscribeSession,
} from '@/api/authSession'
import type { AuthSession } from '@/types/auth'
import { toSession } from '@/types/auth'

/**
 * 登录形态：unknown = 尚未探测 / 后端离线。
 *
 * 守卫只在 **明确 on** 时启用鉴权——离线时宁可放行进单机形态（需求 13 本地优先），
 * 也不能把用户锁在登录页（那是「离线不可用」的另一种写法）。
 */
export type AuthMode = 'unknown' | 'on' | 'off'

export const useAuthStore = defineStore('auth', () => {
  const mode = ref<AuthMode>('unknown')
  const session = ref<AuthSession | null>(loadSession())
  /** 单飞探测：守卫每次导航都会调，必须只发一次请求。 */
  let probe: Promise<void> | null = null

  const isAuthed = computed(() => Boolean(session.value))
  const modeOn = computed(() => mode.value === 'on')
  const mustChangePassword = computed(() => Boolean(session.value?.user.must_change_password))
  const displayName = computed(
    () => session.value?.user.display_name || session.value?.user.username || '',
  )

  /** main.ts 调用一次：把 authSession 模块的会话变化同步进响应式状态。 */
  function init() {
    subscribeSession((next) => {
      session.value = next
    })
  }

  /**
   * 探测登录开关（GET /auth/mode，公开端点）。
   *
   * 成功：on/off 并缓存；失败（后端离线）：保持 unknown → 守卫放行，
   * 下次导航会再次尝试（请求失败极快，不做额外节流）。
   */
  async function ensureModeLoaded(): Promise<void> {
    if (mode.value !== 'unknown') return
    if (probe) return probe
    probe = fetchAuthMode()
      .then((info) => {
        mode.value = info.auth_enabled ? 'on' : 'off'
        cacheMode(info.auth_enabled)
      })
      .catch(() => {
        /* 后端离线：保持 unknown，按单机形态放行（离线优先） */
      })
      .finally(() => {
        probe = null
      })
    return probe
  }

  async function login(username: string, password: string): Promise<void> {
    const payload = await loginApi(username, password)
    saveSession(toSession(payload))
  }

  /**
   * 退出登录：先尽力撤销服务端 refresh token，再清本地会话。
   * 网络失败不阻塞退出——本地清理才是「退出」语义本身（SECURITY §四）。
   */
  async function logout(): Promise<void> {
    const refreshToken = session.value?.refreshToken
    try {
      if (refreshToken) await logoutApi(refreshToken)
    } catch {
      /* 离线 / 令牌已失效：继续本地清理 */
    } finally {
      clearSession()
    }
  }

  /** 只清本地（改密成功后强制重新登录用）。 */
  function clear() {
    clearSession()
  }

  return {
    mode,
    session,
    isAuthed,
    modeOn,
    mustChangePassword,
    displayName,
    init,
    ensureModeLoaded,
    login,
    logout,
    clear,
  }
})