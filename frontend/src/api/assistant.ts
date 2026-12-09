/**
 * AI 助手 v2 API（M4b-B，AI助手与数据管理 §4.1 / §4.2）。
 *
 * 两块：
 * 1. REST（会话 CRUD / 工具 confirm-reject）走统一 axios client（Bearer 注入与 401 单飞刷新）；
 * 2. SSE 走 **fetch + ReadableStream**（D-29：EventSource 只支持 GET 不能带 body），
 *    手动挂 Bearer；401 复用 client 导出的单飞刷新后重试一次；断线重连一次后降级
 *    （§4.2「客户端断线重连一次，不做服务端事件重放」）。
 */
import client, { rotateSession } from './client'
import { getAccessToken } from './authSession'
import type { ApiEnvelope } from '@/types/api'
import type {
  ChatStreamEvent,
  ChatStreamPayload,
  Conversation,
  ConversationDetail,
  ToolOutcome,
} from '@/types/assistant'

// ── REST ────────────────────────────────────────────────────────────────
export function listConversations(
  cursor?: string | null,
): Promise<{ items: Conversation[]; nextCursor: string | null }> {
  return client
    .get<ApiEnvelope<Conversation[]>>('/assistant/conversations', {
      params: cursor ? { cursor } : undefined,
    })
    .then((r) => ({
      items: r.data.data ?? [],
      nextCursor: r.data.meta?.next_cursor ?? null,
    }))
}

export function createConversation(title?: string): Promise<Conversation> {
  return client
    .post<ApiEnvelope<Conversation>>('/assistant/conversations', title ? { title } : {})
    .then((r) => r.data.data as Conversation)
}

export function fetchConversationDetail(
  id: number,
  cursor?: number | null,
): Promise<ConversationDetail> {
  return client
    .get<ApiEnvelope<ConversationDetail>>(`/assistant/conversations/${id}`, {
      params: cursor ? { cursor } : undefined,
    })
    .then((r) => r.data.data as ConversationDetail)
}

export function renameConversation(id: number, title: string): Promise<Conversation> {
  return client
    .patch<ApiEnvelope<Conversation>>(`/assistant/conversations/${id}`, { title })
    .then((r) => r.data.data as Conversation)
}

export function deleteConversation(id: number): Promise<void> {
  return client.delete(`/assistant/conversations/${id}`).then(() => undefined)
}

export function confirmToolCall(toolCallId: string): Promise<ToolOutcome> {
  return client
    .post<ApiEnvelope<ToolOutcome>>(`/assistant/tool-calls/${toolCallId}/confirm`)
    .then((r) => r.data.data as ToolOutcome)
}

export function rejectToolCall(toolCallId: string, reason?: string): Promise<ToolOutcome> {
  return client
    .post<ApiEnvelope<ToolOutcome>>(
      `/assistant/tool-calls/${toolCallId}/reject`,
      reason ? { reason } : {},
    )
    .then((r) => r.data.data as ToolOutcome)
}

// ── SSE（fetch + ReadableStream，§4.2）──────────────────────────────────
const IS_ELECTRON = typeof navigator !== 'undefined' && navigator.userAgent.includes('Electron')

/** 与 client.ts 的 baseURL 同口径（axios 拦截器管不到 fetch，这里自建）。 */
function apiBase(): string {
  return import.meta.env.VITE_API_BASE_URL || (IS_ELECTRON ? 'http://127.0.0.1:8000/api/v1' : '/api/v1')
}

async function openStream(payload: ChatStreamPayload, signal?: AbortSignal): Promise<Response> {
  return fetch(`${apiBase()}/assistant/chat/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      Authorization: `Bearer ${getAccessToken()}`,
    },
    body: JSON.stringify(payload),
    signal,
  })
}

/** 非 200 响应转成可读错误（404 会话不存在 / 409 / 500 等）。 */
async function toError(resp: Response): Promise<Error> {
  let message = `请求失败（HTTP ${resp.status}）`
  try {
    const body = (await resp.json()) as { error?: { message?: string }; detail?: string }
    message = body?.error?.message || body?.detail || message
  } catch {
    /* 非 JSON body：保持兜底文案 */
  }
  return new Error(message)
}

/**
 * 解析一个 SSE 块（`\n\n` 分隔）；心跳 `: ping` 与坏帧静默跳过。
 * data 按行累加（当前服务端单行，兼容标准多行写法）。
 */
function emitBlock(block: string, onEvent: (evt: ChatStreamEvent) => void): void {
  const trimmed = block.trim()
  if (!trimmed || trimmed.startsWith(':')) return
  let event = ''
  let data = ''
  for (const line of trimmed.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7).trim()
    else if (line.startsWith('data: ')) data += line.slice(6)
  }
  if (!event || !data) return
  try {
    onEvent({ event, data: JSON.parse(data) } as ChatStreamEvent)
  } catch {
    /* 坏帧不中断整条流 */
  }
}

async function consume(
  body: ReadableStream<Uint8Array>,
  onEvent: (evt: ChatStreamEvent) => void,
): Promise<void> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let sep = buffer.indexOf('\n\n')
      while (sep >= 0) {
        emitBlock(buffer.slice(0, sep), onEvent)
        buffer = buffer.slice(sep + 2)
        sep = buffer.indexOf('\n\n')
      }
    }
    // 尾块没有分隔符收尾（服务端正常路径不会出现，防御一下）
    if (buffer.trim()) emitBlock(buffer, onEvent)
  } finally {
    reader.releaseLock()
  }
}

/**
 * 流式对话。返回时流已自然结束（done 或 error 帧已回调）；
 * 主动中断抛 `AbortError`，调用方据此保留已渲染部分文本（§4.2 断流语义）。
 */
export async function streamChat(
  payload: ChatStreamPayload,
  onEvent: (evt: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let authRetried = false
  let netRetried = false
  for (;;) {
    let resp: Response
    try {
      resp = await openStream(payload, signal)
    } catch (err) {
      // 主动中断不算断流；网络层失败按 §4.2 重连一次，再失败上抛
      if ((err as Error).name === 'AbortError' || signal?.aborted) throw err
      if (!netRetried) {
        netRetried = true
        continue
      }
      throw err
    }
    if (resp.status === 401 && !authRetried) {
      authRetried = true
      if (await rotateSession()) continue
    }
    if (!resp.ok) throw await toError(resp)
    if (!resp.body) throw new Error('浏览器不支持流式响应')
    await consume(resp.body, onEvent)
    return
  }
}