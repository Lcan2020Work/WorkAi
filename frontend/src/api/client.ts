import axios from 'axios'

/** Electron 渲染进程：直连本机后端，后端未起时产生网络层失败以触发离线队列。 */
const IS_ELECTRON = typeof navigator !== 'undefined' && navigator.userAgent.includes('Electron')

/** 统一 API 客户端：开发期走 vite proxy，生产 / APP 期可用 VITE_API_BASE_URL 覆盖。 */
const client = axios.create({
  baseURL:
    import.meta.env.VITE_API_BASE_URL ||
    (IS_ELECTRON ? 'http://127.0.0.1:8000/api/v1' : '/api/v1'),
  timeout: 30000,
})

const MUTATIONS = new Set(['post', 'patch', 'put', 'delete'])

/** 已进入离线队列的错误：拦截器统一提示过，调用方可跳过再次报错。 */
export function isQueuedError(err: unknown): boolean {
  return Boolean((err as { queued?: boolean } | null)?.queued)
}

client.interceptors.response.use(
  (response) => response,
  async (error) => {
    const detail = error?.response?.data?.detail
    error.message = typeof detail === 'string' ? detail : (error.message ?? '网络请求失败')

    const method = String(error.config?.method ?? '').toLowerCase()
    const url = String(error.config?.url ?? '')
    if (!error.response && MUTATIONS.has(method) && url.startsWith('/')) {
      // 网络层失败（离线 / 后端未启动）：写操作进入离线队列，联网后自动重放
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
        await useOfflineStore().enqueue(method, url, data)
        error.queued = true
        useToastStore().push('网络不可用：已存入离线队列，联网后自动同步', 'info')
      } catch {
        /* pinia 未就绪或本地存储不可用时保持原错误 */
      }
    }
    return Promise.reject(error)
  },
)

export default client
