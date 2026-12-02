import axios from 'axios'
import type { InternalAxiosRequestConfig } from 'axios'

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 同步自身的请求不进离线队列，避免「把同步请求排队再触发同步」的自指循环。 */
    __noQueue?: boolean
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

client.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (deviceId) config.headers.set('X-Device-Id', deviceId)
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
    // 新接口给 error.code，旧接口给 detail；优先展示服务端原因，别让离线提示盖住真实错误
    const data = error?.response?.data
    const serverMsg = typeof data?.detail === 'string' ? data.detail : data?.error?.message
    error.message = down
      ? '后端未连接：当前离线模式，数据保留在本机'
      : typeof serverMsg === 'string'
        ? serverMsg
        : (error.message ?? '网络请求失败')

    const method = String(error.config?.method ?? '').toLowerCase()
    const url = String(error.config?.url ?? '')
    if (
      down &&
      MUTATIONS.has(method) &&
      url.startsWith('/') &&
      !error.config?.__noQueue
    ) {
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
