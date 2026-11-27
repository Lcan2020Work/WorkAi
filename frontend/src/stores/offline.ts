import { defineStore } from 'pinia'
import { ref } from 'vue'

import client from '@/api/client'
import { useToastStore } from '@/stores/toast'
import * as idb from '@/utils/idb'

/** 离线同步队列：断网时暂存写操作，联网后按序重放。 */
export const useOfflineStore = defineStore('offline', () => {
  const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)
  const pending = ref(0)
  let flushing = false
  let timer = 0

  async function refreshCount() {
    try {
      pending.value = await idb.queueCount()
    } catch {
      pending.value = 0
    }
  }

  async function enqueue(method: string, url: string, data?: unknown) {
    await idb.queuePush({ method, url, data, ts: Date.now() })
    await refreshCount()
    void flush()
  }

  /** 按入队顺序重放；网络失败保留队列，服务端拒绝（4xx）则丢弃避免死循环。 */
  async function flush() {
    if (flushing || !online.value) return
    flushing = true
    try {
      for (;;) {
        const items = await idb.queueAll()
        if (!items.length) break
        const item = items[0]
        try {
          await client.request({
            method: item.method as 'post',
            url: item.url,
            data: item.data,
          })
          await idb.queueRemove(item.seq as number)
        } catch (err) {
          const status = (err as { response?: { status?: number } })?.response?.status
          if (status && status >= 400 && status < 500) {
            await idb.queueRemove(item.seq as number)
            useToastStore().push('一条离线操作已失效（数据可能已变更），已丢弃', 'info')
            continue
          }
          break
        }
      }
      const left = await idb.queueAll()
      if (left.length === 0 && pending.value > 0) {
        useToastStore().push('离线队列已同步完成')
      }
    } catch {
      /* IndexedDB 异常时静默，等待下次重试 */
    } finally {
      flushing = false
      await refreshCount()
    }
  }

  function init() {
    window.addEventListener('online', () => {
      online.value = true
      void flush()
    })
    window.addEventListener('offline', () => {
      online.value = false
    })
    timer = window.setInterval(() => {
      if (pending.value && online.value) void flush()
    }, 30000)
    void refreshCount()
  }

  function destroy() {
    window.clearInterval(timer)
  }

  return { online, pending, enqueue, flush, init, destroy, refreshCount }
})
