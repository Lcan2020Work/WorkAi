<script setup lang="ts">
/**
 * AI 助手 v2 页面（M4b-B，AI助手与数据管理 §9 `/assistant`）。
 *
 * 相比 v1 的四件事：SSE 流式渲染（fetch ReadableStream）、会话历史侧栏、
 * 工具确认卡（参数回显 / 确认 / 拒绝）、RAG 引用角标；离线时输入区置灰并明示
 * 「需要联网」（§4.5：对话是在线写，不静默入队）。
 */
import { storeToRefs } from 'pinia'
import { computed, nextTick, ref, watch } from 'vue'

import ToolConfirmCard from '@/components/business/ToolConfirmCard.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import { useViewMode } from '@/composables/useViewMode'
import { useAssistantStore } from '@/stores/assistant'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { AssistantMessage, Conversation } from '@/types/assistant'
import type { HudSegment } from '@/types/hud'
import { prettyDateTime } from '@/utils/date'
import { openReport } from '@/utils/fx'

const store = useAssistantStore()
const {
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
} = storeToRefs(store)
const input = ref('')
const useRag = ref(true)
const scroller = ref<HTMLElement | null>(null)
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')
const offline = useOfflineStore()

/* 在线写纪律（§4.5）：网卡与后端两个维度都通才允许对话 */
const canChat = computed(() => offline.online && offline.backendUp !== false)
const inputDisabled = computed(() => streaming.value || !canChat.value)

/* 驾驶舱灯条延伸：LINK / AI 流式信标 / 消息数（点击回顶） */
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${canChat.value ? 'OK' : 'DOWN'}`,
    tone: canChat.value ? 'ok' : 'bad',
    beacon: !canChat.value,
    action: true,
    title: '点击立即同步',
  },
  {
    key: 'ai',
    label: streaming.value ? 'AI·STREAM' : 'AI·READY',
    tone: streaming.value ? 'ok' : undefined,
    beacon: streaming.value,
    title: streaming.value ? '推理中' : '等待提问',
  },
  {
    key: 'msg',
    label: `MSG·${messages.value.length}`,
    action: true,
    title: '回到会话顶部',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') {
    void offline.flush(true).then(() => offline.refreshState())
  } else if (key === 'msg') {
    scroller.value?.scrollTo({ top: 0, behavior: 'smooth' })
  }
}

const suggestions = [
  '我这周完成了哪些核心工作？',
  '帮我总结一下最近的阻塞点',
  '今天应优先处理什么？',
]

/* ── 侧栏：新建 / 选择 / 改名 / 删除 ─────────────────────────────── */
const editingId = ref<number | null>(null)
const editingTitle = ref('')

store.loadConversations(true)

function onNewConversation() {
  store.newConversation()
  input.value = ''
}

function onSelect(conv: Conversation) {
  if (conv.id === activeId.value) return
  editingId.value = null
  void store.selectConversation(conv.id)
}

function startRename(conv: Conversation) {
  editingId.value = conv.id
  editingTitle.value = conv.title
  void nextTick(() => {
    const el = document.getElementById(`conv-rename-${conv.id}`) as HTMLInputElement | null
    el?.focus()
    el?.select()
  })
}

async function commitRename() {
  if (editingId.value == null) return
  const id = editingId.value
  const title = editingTitle.value.trim()
  editingId.value = null
  if (!title) return
  try {
    await store.renameConversation(id, title)
  } catch (err) {
    useToastStore().pushError(err, '改名失败')
  }
}

async function onRemove(conv: Conversation) {
  if (!window.confirm(`删除会话「${conv.title}」？消息将不可见（软删）。`)) return
  try {
    await store.removeConversation(conv.id)
  } catch (err) {
    useToastStore().pushError(err, '删除失败')
  }
}

/* ── 消息区 ──────────────────────────────────────────────────────── */
const expandedRefs = ref<Set<number>>(new Set())

function toggleRefs(messageId: number) {
  const next = new Set(expandedRefs.value)
  if (next.has(messageId)) next.delete(messageId)
  else next.add(messageId)
  expandedRefs.value = next
}

function refPath(type: string): string {
  return type === '经验' ? '/experience' : '/kb'
}

/** 最后一条 assistant 消息是否还在等首字（显示「正在分析」占位）。 */
const awaitingFirstToken = computed(() => {
  if (!streaming.value) return false
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const m = messages.value[i]
    if (m.role === 'assistant') return !m.content && !m.tool_call_id
  }
  return true // meta 未到的瞬间（用户消息刚入列）
})

const isLastMessage = (index: number) => index === messages.value.length - 1

/* ── 发送 ────────────────────────────────────────────────────────── */
async function onSubmit(text?: string) {
  const query = (text ?? input.value).trim()
  if (!query || streaming.value || !canChat.value) return
  input.value = ''
  await store.send(query, useRag.value)
}

watch(
  () => messages.value.length,
  async () => {
    await nextTick()
    scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
  },
)

/* 流式增量：内容变化也要跟底（长度不变但文本在增长） */
watch(
  () => messages.value.map((m) => m.content.length).join(','),
  async () => {
    await nextTick()
    scroller.value?.scrollTo({ top: scroller.value.scrollHeight })
  },
)

function bubbleClass(m: AssistantMessage) {
  return ['chat-bubble', m.role]
}
</script>

<template>
  <GlassCard :level="2" class="stagger-in flex h-[calc(100vh-190px)] min-h-120 flex-col !p-0">
    <div class="flex min-h-0 flex-1">
      <!-- 侧栏：会话历史（窄屏折叠，用顶部下拉代替） -->
      <aside class="hidden w-64 shrink-0 flex-col border-r border-white/10 md:flex">
        <div class="flex gap-2 p-3">
          <button class="btn-glow btn-primary btn-sm flex-1" type="button" @click="onNewConversation">
            ＋ 新对话
          </button>
        </div>
        <div class="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
          <div
            v-for="conv in conversations"
            :key="conv.id"
            :class="[
              'conv-item group rounded-xl px-3 py-2 transition',
              conv.id === activeId ? 'conv-active' : 'hover:bg-white/5',
            ]"
            @click="onSelect(conv)"
          >
            <input
              v-if="editingId === conv.id"
              :id="`conv-rename-${conv.id}`"
              v-model="editingTitle"
              class="field-input !py-1 text-xs"
              @click.stop
              @keydown.enter.prevent="commitRename"
              @keydown.esc.prevent="editingId = null"
              @blur="commitRename"
            />
            <template v-else>
              <div class="flex items-center gap-1">
                <span class="min-w-0 flex-1 truncate text-sm">{{ conv.title }}</span>
                <button
                  class="conv-action text-[11px]"
                  type="button"
                  title="改名"
                  @click.stop="startRename(conv)"
                >
                  ✎
                </button>
                <button
                  class="conv-action text-[11px]"
                  type="button"
                  title="删除"
                  @click.stop="onRemove(conv)"
                >
                  ✕
                </button>
              </div>
              <div class="mt-0.5 text-[10px] section-muted">
                {{ prettyDateTime(conv.last_message_at ?? conv.created_at) }}
              </div>
            </template>
          </div>
          <div v-if="!conversations.length && !loadingList" class="px-3 py-6 text-center text-xs section-muted">
            暂无历史会话<br />发出第一条消息即自动建档
          </div>
          <button
            v-if="convCursor"
            class="btn-glow btn-ghost btn-sm w-full"
            type="button"
            :disabled="loadingList"
            @click="store.loadMoreConversations()"
          >
            加载更多
          </button>
        </div>
      </aside>

      <!-- 主区 -->
      <div class="flex min-w-0 flex-1 flex-col">
        <div class="flex flex-wrap items-center gap-2 border-b border-white/10 px-4 py-3">
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="openReport('day')">
            ✍ 生成日报
          </button>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="openReport('week')">
            ✍ 生成周报
          </button>
          <span class="hidden text-xs section-muted lg:inline">报告支持一键复制与语音朗读 · Ctrl+K 可随处呼出</span>
          <!-- 窄屏会话切换 -->
          <div class="ml-auto flex items-center gap-2 md:hidden">
            <select
              class="field-input max-w-36 !py-1 text-xs"
              :value="activeId ?? ''"
              @change="
                ($event) => {
                  const v = Number(($event.target as HTMLSelectElement).value)
                  const conv = conversations.find((c) => c.id === v)
                  if (conv) onSelect(conv)
                }
              "
            >
              <option value="">新对话</option>
              <option v-for="conv in conversations" :key="conv.id" :value="conv.id">
                {{ conv.title }}
              </option>
            </select>
            <button class="btn-glow btn-ghost btn-sm" type="button" @click="onNewConversation">＋</button>
          </div>
        </div>

        <HudSysbar v-if="isCockpit" class="mx-4 mt-3" :segments="sysSegments" @select="onSysSelect" />

        <div ref="scroller" class="flex flex-1 flex-col gap-4 overflow-y-auto px-4 py-4">
          <button
            v-if="messageCursor"
            class="btn-glow btn-ghost btn-sm mx-auto"
            type="button"
            :disabled="loadingDetail"
            @click="store.loadEarlier()"
          >
            加载更早消息
          </button>

          <!-- 空态：欢迎语（不入库，纯展示） -->
          <div
            v-if="!messages.length && !loadingDetail"
            class="flex flex-col items-center gap-3 py-10 text-center"
          >
            <span class="glow-orb h-12 w-12 text-sm font-bold">AI</span>
            <p class="text-sm section-muted">
              你好！我是你的工作助手。<br />支持流式回答、历史会话与工具调用（写操作需人工确认）。
            </p>
          </div>

          <template v-for="(m, i) in messages" :key="m.id">
            <div :class="['flex items-end gap-3', m.role === 'user' ? 'flex-row-reverse' : '']">
              <span v-if="m.role === 'assistant'" class="glow-orb h-8 w-8 shrink-0 text-xs font-bold">
                AI
              </span>
              <div class="max-w-[82%] min-w-0">
                <div
                  :class="[
                    ...bubbleClass(m),
                    {
                      'typing-cursor': streaming && m.role === 'assistant' && isLastMessage(i) && m.content,
                    },
                  ]"
                >
                  {{ m.content }}
                </div>
                <div
                  v-if="m.role === 'assistant' && m.source === 'mock'"
                  class="mt-1 text-[11px] chat-source"
                >
                  本地规则分析
                </div>

                <!-- RAG 引用角标（§4.4：refs 随 done 帧回传） -->
                <div v-if="m.role === 'assistant' && m.refs?.length" class="mt-1 text-[11px]">
                  <button class="ref-toggle" type="button" @click="toggleRefs(m.id)">
                    📚 引用 {{ m.refs.length }} {{ expandedRefs.has(m.id) ? '▾' : '▸' }}
                  </button>
                  <ul v-if="expandedRefs.has(m.id)" class="mt-1 space-y-0.5">
                    <li v-for="r in m.refs" :key="`${r.type}-${r.id}`" class="section-muted">
                      <router-link :to="refPath(r.type)" class="ref-link">
                        [{{ r.type }}] {{ r.title }}
                      </router-link>
                    </li>
                  </ul>
                </div>

                <!-- 工具确认卡（两段式，§4.3） -->
                <ToolConfirmCard
                  v-if="m.tool_call_id && m.tool_status"
                  :message="m"
                  :busy="toolBusy === m.tool_call_id"
                  @confirm="store.confirmTool"
                  @reject="(id) => store.rejectTool(id)"
                />
              </div>
            </div>
          </template>

          <div v-if="awaitingFirstToken" class="flex items-end gap-3">
            <span class="glow-orb h-8 w-8 shrink-0 text-xs font-bold">AI</span>
            <div class="chat-bubble assistant typing-cursor">正在分析你的工作数据</div>
          </div>

          <div v-if="streamError" class="mx-auto rounded-xl bg-rose-500/10 px-4 py-2 text-xs text-rose-300">
            {{ streamError }}
          </div>
        </div>

        <!-- 输入区 -->
        <div class="border-t border-white/10 p-3">
          <div v-if="!canChat" class="mb-2 rounded-xl bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300">
            当前离线：AI 对话需要联网（在线写，不进入离线队列），网络恢复后可直接继续。
          </div>
          <div class="mb-2 flex flex-wrap gap-2">
            <button
              v-for="s in suggestions"
              :key="s"
              class="btn-glow btn-ghost btn-sm"
              type="button"
              :disabled="inputDisabled"
              @click="onSubmit(s)"
            >
              {{ s }}
            </button>
          </div>
          <form class="flex items-center gap-3" @submit.prevent="onSubmit()">
            <label class="flex shrink-0 cursor-pointer items-center gap-1 text-[11px] section-muted" title="检索知识库与经验素材（FTS5 本地检索）">
              <input v-model="useRag" type="checkbox" :disabled="streaming" />
              RAG
            </label>
            <input
              v-model="input"
              class="field-input min-w-0 flex-1"
              :placeholder="canChat ? '问我关于工作的任何问题…（写操作会先给出确认卡）' : '离线中：需要联网才能对话'"
              :disabled="inputDisabled"
            />
            <GlowButton v-if="!streaming" type="submit" :disabled="!canChat">发送</GlowButton>
            <GlowButton v-else variant="danger" type="button" @click="store.stop()">停止</GlowButton>
          </form>
        </div>
      </div>
    </div>
  </GlassCard>
</template>

<style scoped>
.conv-item {
  cursor: pointer;
}
.conv-active {
  background: color-mix(in srgb, var(--primary) 14%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--primary) 35%, transparent);
}
.conv-action {
  opacity: 0;
  transition: opacity 0.15s;
  color: var(--text-muted, #94a3b8);
}
.group:hover .conv-action {
  opacity: 1;
}
.ref-toggle {
  color: var(--primary);
}
.ref-link {
  text-decoration: underline;
  text-underline-offset: 2px;
}
</style>