/** AI 对话相关类型，与后端 schemas/chat.py 对齐。 */
export type ChatRole = 'user' | 'assistant'

export type ChatSource = 'model' | 'mock'

export interface ChatMessage {
  role: ChatRole
  content: string
  source?: ChatSource
}
