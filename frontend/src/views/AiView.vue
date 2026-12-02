<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

import ChatBubble from '@/components/business/ChatBubble.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import { useAiChat } from '@/composables/useAiChat'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import type { HudSegment } from '@/types/hud'
import { openReport } from '@/utils/fx'

const { messages, sending, send } = useAiChat()
const input = ref('')
const scroller = ref<HTMLElement | null>(null)
const { mode } = useViewMode()
const isCockpit = computed(() => mode.value === 'cockpit')
const offline = useOfflineStore()

/* 驾驶舱灯条延伸：推理中 STREAM beacon，源标识 MODEL/LOCAL，点击灯操控 */
const linkOk = computed(() => offline.online && offline.backendUp !== false)
const lastSource = computed(() => {
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const m = messages.value[i]
    if (m.role === 'assistant' && m.source) return m.source
  }
  return 'mock'
})
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  {
    key: 'ai',
    label: sending.value ? 'AI·STREAM' : `AI·${lastSource.value === 'model' ? 'MODEL' : 'LOCAL'}`,
    tone: sending.value ? 'ok' : undefined,
    beacon: sending.value,
    title: sending.value ? '推理中' : '上次应答源',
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

watch(
  messages,
  async () => {
    await nextTick()
    scroller.value?.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
  },
  { deep: true },
)

async function onSubmit(text?: string) {
  const query = (text ?? input.value).trim()
  if (!query || sending.value) return
  input.value = ''
  await send(query)
}
</script>

<template>
  <GlassCard :level="2" class="stagger-in flex h-[calc(100vh-190px)] min-h-120 flex-col p-6">
    <div class="mb-4 flex flex-wrap items-center gap-2">
      <button class="btn-glow btn-ghost btn-sm" type="button" @click="openReport('day')">
        ✍ 生成日报
      </button>
      <button class="btn-glow btn-ghost btn-sm" type="button" @click="openReport('week')">
        ✍ 生成周报
      </button>
      <span class="text-xs section-muted">报告支持一键复制与语音朗读 · Ctrl+K 可随处呼出</span>
    </div>

    <HudSysbar v-if="isCockpit" class="mb-4" :segments="sysSegments" @select="onSysSelect" />

    <div ref="scroller" class="flex flex-1 flex-col gap-4 overflow-y-auto pr-2">
      <ChatBubble v-for="(m, i) in messages" :key="i" :message="m" />
      <div v-if="sending" class="flex items-end gap-3">
        <span class="glow-orb h-8 w-8 shrink-0 text-xs font-bold">AI</span>
        <div class="chat-bubble assistant typing-cursor">正在分析你的工作数据</div>
      </div>
    </div>

    <div class="mt-4 flex flex-wrap gap-2">
      <button
        v-for="s in suggestions"
        :key="s"
        class="btn-glow btn-ghost btn-sm"
        type="button"
        :disabled="sending"
        @click="onSubmit(s)"
      >
        {{ s }}
      </button>
    </div>

    <form class="mt-4 flex gap-3" @submit.prevent="onSubmit()">
      <input
        v-model="input"
        class="field-input"
        placeholder="问我关于工作的任何问题..."
        :disabled="sending"
      />
      <GlowButton type="submit" :loading="sending">发送</GlowButton>
    </form>
  </GlassCard>
</template>
