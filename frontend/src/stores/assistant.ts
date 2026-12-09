/**
 * AI 助手 v2 会话状态（M4b-B，AI助手与数据管理 §4）。
 *
 * 职责：会话列表 / 当前会话消息 / SSE 流式装配 / 工具两段式动作。
 * 事件语义（§4.2）：meta → delta* / tool_call → done；error 帧落 streamError。
 * 断流：stop() 主动中断保留已渲染部分（服务端同样落已产出文本）；网络异常由
 * api.streamChat 内部重连一次，仍失败则整条判错（一期不做服务端事件重放）。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import * as api from '@/api/assistant'
import { useToastStore } from '@/stores/toast'
import type {
  AssistantMessage,
  ChatStreamEvent,
  Conversation,
  ToolOutcome,
} from '@/types/assistant'

/** 本地乐观消息的临时 id（负数段）：meta 到达后换成服务端真实 id。 */
let tempSeed = 0

export const useAssistantStore = defineStore('assistant', () => {
  const conversations = ref<Conversation[]>([])
  const convCursor = ref<string | null>(null)
  const activeId = ref<number | null>(null)
  const messages = ref<AssistantMessage[]>([])
  const messageCursor = ref<number | null>(null)
  const loadingList = ref(false)
  const loadingDetail = ref(false)
  const streaming = ref(false)
  const streamError = ref<string | null>(null)
  /** 正在 confirm / reject 的 tool_call_id（按钮转圈 + 防二次点击）。 */
  const toolBusy = ref<string | null>(null)

  let controller: AbortController | null = null

  /** 最近一条 assistant 消息：delta / tool_call / done 的落点。 */
  function lastAssistant(): AssistantMessage | null {
    for (let i = messages.value.length - 1; i >= 0; i--) {
      if (messages.value[i].role === 'assistant') return messages.value[i]
    }
    return null
  }

  /** 当前等待确认的工具提议（一期一条助手回复最多一个，§3.2）。 */
  const pendingTool = computed(() => {
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.tool_status === 'proposed' && m.tool_call_id) return m
    }
    return null
  })

  function onEvent(evt: ChatStreamEvent) {
    if (evt.event === 'meta') {
      activeId.value = evt.data.conversation_id
      messages.value.push({
        id: evt.data.message_id,
        conversation_id: evt.data.conversation_id,
        role: 'assistant',
        content: '',
        source: evt.data.source,
        refs: evt.data.refs ?? null,
      })
    } else if (evt.event === 'delta') {
      const last = lastAssistant()
      if (last) last.content += evt.data.text
    } else if (evt.event === 'tool_call') {
      const last = lastAssistant()
      if (last) {
        last.tool_call_id = evt.data.tool_call_id
        last.tool_name = evt.data.name
        last.tool_args = evt.data.args
        last.tool_status = 'proposed'
      }
    } else if (evt.event === 'done') {
      const last = lastAssistant()
      if (last) {
        last.source = evt.data.source
        if (evt.data.refs) last.refs = evt.data.refs
      }
    } else if (evt.event === 'error') {
      streamError.value = evt.data.message
      // 空占位（还没吐任何字且没有工具提议）直接收回，避免空气泡
      const last = lastAssistant()
      if (last && !last.content && !last.tool_call_id) messages.value.pop()
    }
  }

  /** 发送一轮对话：乐观落用户消息 → SSE 流式 → done 后刷新侧栏（自动命名/排序）。 */
  async function send(query: string, useRag = true) {
    const text = query.trim()
    if (!text || streaming.value) return
    streamError.value = null
    streaming.value = true
    controller = new AbortController()
    messages.value.push({
      id: -(++tempSeed),
      conversation_id: activeId.value ?? 0,
      role: 'user',
      content: text,
    })
    try {
      await api.streamChat(
        { conversation_id: activeId.value, query: text, use_rag: useRag },
        onEvent,
        controller.signal,
      )
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        // 主动停止：保留已渲染部分；空占位收回
        const last = lastAssistant()
        if (last && !last.content && !last.tool_call_id) messages.value.pop()
      } else {
        streamError.value = err instanceof Error ? err.message : String(err)
        const last = lastAssistant()
        if (last && !last.content && !last.tool_call_id) messages.value.pop()
      }
    } finally {
      streaming.value = false
      controller = null
    }
    // 侧栏刷新：新会话自动命名 + last_message_at 排序（成功与否都拉一次，失败静默）
    void loadConversations(true)
  }

  /** 主动中断（§4.2 断流语义：服务端落已产出部分，不回放）。 */
  function stop() {
    controller?.abort()
  }

  async function loadConversations(reset = false) {
    if (loadingList.value) return
    loadingList.value = true
    try {
      const { items, nextCursor } = await api.listConversations(reset ? null : convCursor.value)
      conversations.value = reset ? items : [...conversations.value, ...items]
      convCursor.value = nextCursor
    } catch {
      /* 侧栏非关键路径：失败保留现有列表，避免打断对话 */
    } finally {
      loadingList.value = false
    }
  }

  async function loadMoreConversations() {
    if (!convCursor.value) return
    await loadConversations(false)
  }

  async function selectConversation(id: number) {
    if (streaming.value) stop()
    activeId.value = id
    loadingDetail.value = true
    streamError.value = null
    try {
      const detail = await api.fetchConversationDetail(id)
      if (activeId.value !== id) return // 加载期间又切了会话
      messages.value = detail.messages
      messageCursor.value = detail.next_cursor ?? null
    } catch (err) {
      useToastStore().pushError(err, '会话加载失败')
    } finally {
      loadingDetail.value = false
    }
  }

  /** 消息分页向旧翻（§4.1 详情接口 cursor）。 */
  async function loadEarlier() {
    if (activeId.value == null || !messageCursor.value || loadingDetail.value) return
    loadingDetail.value = true
    try {
      const detail = await api.fetchConversationDetail(activeId.value, messageCursor.value)
      messages.value = [...detail.messages, ...messages.value]
      messageCursor.value = detail.next_cursor ?? null
    } catch (err) {
      useToastStore().pushError(err, '更早消息加载失败')
    } finally {
      loadingDetail.value = false
    }
  }

  /** 新对话：不预建空会话（懒建——首条消息由 SSE 在服务端创建），避免空会话污染侧栏。 */
  function newConversation() {
    if (streaming.value) stop()
    activeId.value = null
    messages.value = []
    messageCursor.value = null
    streamError.value = null
  }

  async function renameConversation(id: number, title: string) {
    const conv = await api.renameConversation(id, title.trim() || '新对话')
    conversations.value = conversations.value.map((c) => (c.id === id ? conv : c))
  }

  async function removeConversation(id: number) {
    await api.deleteConversation(id)
    conversations.value = conversations.value.filter((c) => c.id !== id)
    if (activeId.value === id) newConversation()
  }

  /** confirm/reject 落定：按 tool_call_id 回写本地消息状态（幂等接口返回既有结果）。 */
  function applyOutcome(out: ToolOutcome) {
    const msg = messages.value.find((m) => m.tool_call_id === out.tool_call_id)
    if (msg) {
      msg.tool_status = out.tool_status
      msg.tool_result = out.result
    }
  }

  async function confirmTool(toolCallId: string) {
    if (toolBusy.value) return
    toolBusy.value = toolCallId
    const toast = useToastStore()
    try {
      const out = await api.confirmToolCall(toolCallId)
      applyOutcome(out)
      if (out.result && typeof out.result.error === 'string') {
        toast.push(`执行失败：${out.result.error}`, 'danger')
      } else if (out.tool_status === 'expired') {
        toast.push('该提议已过期，未执行', 'warning')
      } else {
        toast.push('已确认执行')
      }
    } catch (err) {
      // 403（越权/权限点不足）：后端已置 rejected 并留 denied 审计，本地同步展示
      const status = (err as { response?: { status?: number } })?.response?.status
      if (status === 403) {
        const msg = messages.value.find((m) => m.tool_call_id === toolCallId)
        applyOutcome({
          tool_call_id: toolCallId,
          tool_name: msg?.tool_name ?? 'create_task',
          tool_status: 'rejected',
          result: { denied_reason: err instanceof Error ? err.message : '权限不足' },
        })
      }
      toast.pushError(err, '确认失败')
    } finally {
      toolBusy.value = null
    }
  }

  async function rejectTool(toolCallId: string, reason?: string) {
    if (toolBusy.value) return
    toolBusy.value = toolCallId
    try {
      applyOutcome(await api.rejectToolCall(toolCallId, reason))
    } catch (err) {
      useToastStore().pushError(err, '拒绝失败')
    } finally {
      toolBusy.value = null
    }
  }

  return {
    conversations,
    convCursor,
    activeId,
    messages,
    messageCursor,
    loadingList,
    loadingDetail,
    streaming,
    streamError,
    toolBusy,
    pendingTool,
    send,
    stop,
    loadConversations,
    loadMoreConversations,
    selectConversation,
    loadEarlier,
    newConversation,
    renameConversation,
    removeConversation,
    confirmTool,
    rejectTool,
  }
})