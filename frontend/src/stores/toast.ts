import { defineStore } from 'pinia'
import { ref } from 'vue'

import { isQueuedError } from '@/api/client'

export type ToastTone = 'success' | 'danger' | 'info' | 'warning'

export interface ToastItem {
  id: number
  message: string
  tone: ToastTone
}

let seed = 0

export const useToastStore = defineStore('toast', () => {
  const toasts = ref<ToastItem[]>([])

  function push(message: string, tone: ToastTone = 'success') {
    const id = ++seed
    toasts.value.push({ id, message, tone })
    setTimeout(() => dismiss(id), 2600)
  }

  function dismiss(id: number) {
    toasts.value = toasts.value.filter((t) => t.id !== id)
  }

  /** 写操作失败的统一提示：离线队列错误已由拦截器提示，这里跳过。 */
  function pushError(err: unknown, fallback = '操作失败') {
    if (isQueuedError(err)) return
    push(err instanceof Error && err.message ? err.message : fallback, 'danger')
  }

  return { toasts, push, pushError, dismiss }
})
