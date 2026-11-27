import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ToastTone = 'success' | 'danger' | 'info'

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

  return { toasts, push, dismiss }
})
