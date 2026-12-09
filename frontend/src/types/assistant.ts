/**
 * AI 助手 v2 类型（M4b-B），对齐后端 `modules/assistant`（AI助手与数据管理 §4）。
 *
 * 与旧 `types/chat.ts` 的差别：v1 只有 `{role, content, source}`；v2 多了
 * 会话归属、RAG 引用（refs）、工具调用四件套（tool_call_id / name / args / status）。
 * 工具参数是确认卡渲染的**唯一来源**（D-30：前端不自行拼接参数）。
 */

export type AssistantSource = 'model' | 'mock'

/** 工具状态机（§4.3）：proposed → executed / rejected / expired（24h 惰性）。 */
export type ToolStatus = 'proposed' | 'executed' | 'rejected' | 'expired'

export type ToolName =
  | 'create_task'
  | 'update_task_status'
  | 'write_review_draft'
  | 'archive_material'
  | 'query_stats'

/** RAG 引用角标（§4.4）：type 是后端 label（'文' / '经验'），id 回指实体。 */
export interface RagRef {
  type: string
  id: number
  title: string
  score?: number
}

export interface Conversation {
  id: number
  title: string
  last_message_at: string | null
  created_at: string
  updated_at: string
  version: number
}

export interface AssistantMessage {
  id: number
  conversation_id: number
  role: 'user' | 'assistant'
  content: string
  source?: AssistantSource | null
  usage?: Record<string, number> | null
  refs?: RagRef[] | null
  tool_call_id?: string | null
  tool_name?: ToolName | null
  tool_args?: Record<string, unknown> | null
  tool_status?: ToolStatus | null
  tool_result?: Record<string, unknown> | null
  created_at?: string | null
  updated_at?: string | null
}

export interface ConversationDetail {
  conversation: Conversation
  messages: AssistantMessage[]
  next_cursor?: number | null
}

/** confirm / reject 的响应（§4.3 幂等：重复确认返回既有结果）。 */
export interface ToolOutcome {
  tool_call_id: string
  tool_name: ToolName
  tool_status: ToolStatus
  result: Record<string, unknown> | null
}

export interface ChatStreamPayload {
  conversation_id?: number | null
  query: string
  use_rag?: boolean
}

/**
 * SSE 事件（§4.2，data 均为单行 JSON）：
 * meta（首帧，新会话在此拿 id）→ delta* / tool_call → done；流内错误走 error 帧。
 */
export type ChatStreamEvent =
  | {
      event: 'meta'
      data: {
        conversation_id: number
        message_id: number
        source: AssistantSource
        refs?: RagRef[] | null
      }
    }
  | { event: 'delta'; data: { text: string } }
  | {
      event: 'tool_call'
      data: { tool_call_id: string; name: ToolName; args: Record<string, unknown> }
    }
  | {
      event: 'done'
      data: {
        message_id: number
        conversation_id: number
        source: AssistantSource
        refs?: RagRef[] | null
      }
    }
  | { event: 'error'; data: { code: string; message: string } }