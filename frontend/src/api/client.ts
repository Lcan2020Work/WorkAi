import axios from 'axios'

/** 统一 API 客户端：开发期走 vite proxy，生产 / APP 期可用 VITE_API_BASE_URL 覆盖。 */
const client = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1',
  timeout: 30000,
})

client.interceptors.response.use(
  (response) => response,
  (error) => {
    const detail = error?.response?.data?.detail
    error.message = typeof detail === 'string' ? detail : (error.message ?? '网络请求失败')
    return Promise.reject(error)
  },
)

export default client
