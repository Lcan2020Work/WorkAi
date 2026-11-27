import { storeToRefs } from 'pinia'

import { useChatStore } from '@/stores/chat'

/** AI 对话入口：消息列表与发送状态。 */
export function useAiChat() {
  const store = useChatStore()
  const { messages, sending } = storeToRefs(store)
  return { messages, sending, send: store.send }
}
