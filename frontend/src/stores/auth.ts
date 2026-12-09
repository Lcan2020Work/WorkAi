import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { fetchAuthMode, login as loginApi, logout as logoutApi } from '@/api/auth'
import { bootstrapSuperadmin as bootstrapApi, fetchSetupStatus } from '@/api/setup'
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
  /** 是否还需要创建首位超级管理员（§2.4，仅登录形态有意义）。 */
  const setupNeeded = ref(false)
  /** 单飞探测：守卫每次导航都会调，必须只发一次请求。 */
  let probe: Promise<void> | null = null
  /** 引导探测只做一次（创建完成后不会再翻回 true）。 */
  let setupChecked = false
  let bootstrapProbe: Promise<void> | null = null

  const isAuthed = computed(() => Boolean(session.value))
  const modeOn = computed(() => mode.value === 'on')
  const mustChangePassword = computed(() => Boolean(session.value?.user.must_change_password))
  const displayName = computed(
    () => session.value?.user.display_name || session.value?.user.username || '',
  )
  /** 登录后默认首屏（users.ext.default_page；白名单三值，缺失/非法回落 /overview）。 */
  const homePath = computed(() => {
    const page = session.value?.user.preferences?.default_page
    return page === '/tasks/today' || page === '/schedule' ? page : '/overview'
  })

  /**
   * 权限点判定（与 app/core/policies.has_permission 同构：整点命中或 `x:*` 前缀通配）。
   *
   * 仅用于前端预防性渲染（隐藏无权限入口、免发注定 403 的请求）；
   * 安全边界仍由后端 require 强制——本地篡改 permissions 最多多露几个入口。
   */
  function can(permission: string): boolean {
    // 单机形态（AUTH off）与开关未探测（后端离线）下无登录会话：后端按本机
    // super_admin 放行，前端不做预判（与守卫「仅明确 on 时启用鉴权」同哲学），
    // 否则默认单机形态会把设置页系统区全部误隐藏。
    if (mode.value !== 'on') return true
    const perms = session.value?.user.permissions ?? []
    if (perms.includes(permission)) return true
    return perms.some((item) => item.endsWith(':*') && permission.startsWith(item.slice(0, -1)))
  }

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
   * 探测是否需要首位超管引导（GET /setup/status，公开端点）。
   *
   * 仅在明确 modeOn 后调用；请求失败按「不需要引导」处理（离线优先，
   * 下次导航再试）——引导绝不能成为离线时的又一道门。
   */
  async function ensureBootstrapChecked(): Promise<void> {
    if (mode.value !== 'on' || setupChecked) return
    if (bootstrapProbe) return bootstrapProbe
    bootstrapProbe = fetchSetupStatus()
      .then((info) => {
        setupNeeded.value = info.needs_bootstrap
        setupChecked = true
      })
      .catch(() => {
        /* 后端离线：本次不引导，下次导航重试 */
      })
      .finally(() => {
        bootstrapProbe = null
      })
    return bootstrapProbe
  }

  /**
   * 首位超管引导（§2.4）：创建即登录——后端返回与 /auth/login 同形的
   * TokenPayload，写入会话后引导状态立即翻面，守卫放行进工作台。
   */
  async function bootstrapSuperadmin(
    username: string,
    password: string,
    displayName?: string,
  ): Promise<void> {
    const payload = await bootstrapApi({
      username,
      password,
      display_name: displayName,
    })
    saveSession(toSession(payload))
    setupNeeded.value = false
    setupChecked = true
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
    setupNeeded,
    isAuthed,
    modeOn,
    mustChangePassword,
    displayName,
    homePath,
    can,
    init,
    ensureModeLoaded,
    ensureBootstrapChecked,
    login,
    bootstrapSuperadmin,
    logout,
    clear,
  }
})
