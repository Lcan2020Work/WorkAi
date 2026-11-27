import { defineStore } from 'pinia'
import { ref } from 'vue'

import { chatWithAi } from '@/api/ai'
import type { ChatMessage } from '@/types/chat'

const GREETING =
  '你好！我是你的工作助手。你可以问我：“我这周完成了哪些核心工作？” 或 “帮我总结一下最近的阻塞点”。'

export const useChatStore = defineStore('chat', () => {
  const messages = ref<ChatMessage[]>([{ role: 'assistant', content: GREETING }])
  const sending = ref(false)

  async function send(query: string) {
    messages.value.push({ role: 'user', content: query })
    sending.value = true
    try {
      const { reply, source } = await chatWithAi(query)
      messages.value.push({ role: 'assistant', content: reply, source })
    } catch (err) {
      messages.value.push({
        role: 'assistant',
        content: `请求失败：${err instanceof Error ? err.message : String(err)}`,
      })
    } finally {
      sending.value = false
    }
  }

  return { messages, sending, send }
})
