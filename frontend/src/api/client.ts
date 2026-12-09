import axios from 'axios'
import type { InternalAxiosRequestConfig } from 'axios'

import {
  clearSession,
  getAccessToken,
  loadSession,
  readCachedMode,
  saveSession,
} from './authSession'
import { toSession } from '@/types/auth'

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 同步自身的请求不进离线队列，避免「把同步请求排队再触发同步」的自指循环。 */
    __noQueue?: boolean
    /** 401 刷新后重放的原请求标记：只重放一次，杜绝「刷新→重放→再 401」的死循环。 */
    __retried?: boolean
  }
}

/** Electron 渲染进程：直连本机后端，后端未起时产生网络层失败以触发离线队列。 */
const IS_ELECTRON = typeof navigator !== 'undefined' && navigator.userAgent.includes('Electron')

/** 统一 API 客户端：开发期走 vite proxy，生产 / APP 期可用 VITE_API_BASE_URL 覆盖。 */
const client = axios.create({
  baseURL:
    import.meta.env.VITE_API_BASE_URL || (IS_ELECTRON ? 'http://127.0.0.1:8000/api/v1' : '/api/v1'),
  timeout: 30000,
})

const MUTATIONS = new Set(['post', 'patch', 'put', 'delete'])

/** 后端存活广播：侧栏指示/同步面板据此显示，而非只看 navigator.onLine。 */
export const BACKEND_EVENT = 'workai:backend'

function markBackend(up: boolean) {
  window.dispatchEvent(new CustomEvent(BACKEND_EVENT, { detail: { up } }))
}

/** Vite 代理在后端未起时回 500/502/504 + 非 JSON body：等价网络层失败，必须走离线队列。 */
function isBackendDown(error: { response?: { status?: number; data?: unknown } }): boolean {
  const resp = error.response
  if (!resp) return true
  if (resp.status === 502 || resp.status === 504) return true
  return (resp.status ?? 0) >= 500 && typeof resp.data !== 'object'
}

/** 已进入离线队列的错误：拦截器统一提示过，调用方可跳过再次报错。 */
export function isQueuedError(err: unknown): boolean {
  return Boolean((err as { queued?: boolean } | null)?.queued)
}

/** 每个安装一个稳定设备号：服务端据此区分写入来源（sync_devices / change_log.device_id）。 */
let deviceId = ''

export function getDeviceId(): string {
  return deviceId
}

export function setDeviceId(id: string): void {
  deviceId = id
}

/** 401 单飞刷新：并发请求同时 401 时只换一次令牌，其余等同一个 Promise 后重放。 */
let rotateInFlight: Promise<boolean> | null = null

/** SSE 走 fetch 绕过 axios 拦截器（api/assistant.ts），401 时复用这同一份单飞刷新。 */
export async function rotateSession(): Promise<boolean> {
  if (rotateInFlight) return rotateInFlight
  const refreshToken = loadSession()?.refreshToken
  if (!refreshToken) return false
  rotateInFlight = (async () => {
    try {
      // 动态 import：api/auth 静态依赖本模块，静态反向引用会形成循环依赖
      const { refreshTokens } = await import('@/api/auth')
      saveSession(toSession(await refreshTokens(refreshToken)))
      return true
    } catch {
      return false
    } finally {
      rotateInFlight = null
    }
  })()
  return rotateInFlight
}

/** 凭据失效回登录页并记住来源；路由未就绪（极早期请求）时静默，守卫会兜底。 */
async function redirectToLogin(): Promise<void> {
  try {
    const { default: router } = await import('@/router')
    const current = router.currentRoute.value
    if (current.path === '/login') return
    await router.replace({ path: '/login', query: { redirect: current.fullPath } })
  } catch {
    /* 路由尚未安装 */
  }
}

/** 首登未改密：跳改密页（M-15 前端出口）。 */
async function redirectToChangePassword(): Promise<void> {
  try {
    const { default: router } = await import('@/router')
    if (router.currentRoute.value.path === '/change-password') return
    await router.replace('/change-password')
  } catch {
    /* 同上 */
  }
}

/** 匿名凭据端点不挂 Bearer；`/auth/change-password` **不在**此列——它靠 Bearer 识别身份。 */
const ANONYMOUS_AUTH = new Set([
  '/auth/login',
  '/auth/refresh',
  '/auth/logout',
  '/auth/mode',
  '/setup/status',
  '/setup/superadmin',
])

client.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (deviceId) config.headers.set('X-Device-Id', deviceId)
  const url = String(config.url ?? '').split('?')[0]
  const token = getAccessToken()
  if (token && !ANONYMOUS_AUTH.has(url)) config.headers.set('Authorization', `Bearer ${token}`)
  return config
})

client.interceptors.response.use(
  (response) => {
    markBackend(true)
    return response
  },
  async (error) => {
    const down = isBackendDown(error)
    markBackend(!down)
    const status = error?.response?.status
    const data = error?.response?.data
    const method = String(error.config?.method ?? '').toLowerCase()
    const url = String(error.config?.url ?? '')

    // 401（凭据过期 / 被撤销）：业务请求先单飞刷新并重放一次；
    // 凭据通道自身（/auth/* 与 /setup/* 引导）不重试——那里没有可刷新的会话。
    const credentialRoute = url.startsWith('/auth/') || url.startsWith('/setup/')
    if (status === 401 && !credentialRoute && !error.config?.__retried) {
      const rotated = await rotateSession()
      if (rotated) {
        error.config.__retried = true
        return client.request(error.config)
      }
      // 刷新失败：只清本地会话；后端在线才踢回登录页——离线时放行保住本地优先（需求 13）
      clearSession()
      if (!down && readCachedMode() !== false) void redirectToLogin()
    }

    // 首登未改密：403 AUTH_PASSWORD_CHANGE_REQUIRED → 引导改密（M-15 前端出口）
    if (status === 403 && data?.error?.code === 'AUTH_PASSWORD_CHANGE_REQUIRED') {
      void redirectToChangePassword()
    }

    // 新接口给 error.code，旧接口给 detail；优先展示服务端原因，别让离线提示盖住真实错误
    const serverMsg = typeof data?.detail === 'string' ? data.detail : data?.error?.message
    error.message = down
      ? '后端未连接：当前离线模式，数据保留在本机'
      : typeof serverMsg === 'string'
        ? serverMsg
        : (error.message ?? '网络请求失败')

    if (down && MUTATIONS.has(method) && url.startsWith('/') && !error.config?.__noQueue) {
      // 网络层失败（离线 / 后端未启动）：记成变更集入队，联网后整批补传（ADR-004）
      try {
        const [{ useOfflineStore }, { useToastStore }] = await Promise.all([
          import('@/stores/offline'),
          import('@/stores/toast'),
        ])
        let data: unknown
        if (typeof error.config?.data === 'string') {
          try {
            data = JSON.parse(error.config.data)
          } catch {
            data = undefined
          }
        }
        await useOfflineStore().enqueueRequest(method, url, data)
        error.queued = true
        useToastStore().push('网络不可用：操作已存入本地队列，联网后自动补传（不会丢）', 'info')
      } catch {
        /* pinia 未就绪或本地存储不可用时保持原错误 */
      }
    }
    return Promise.reject(error)
  },
)

export default client
