<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import ChatBubble from '@/components/business/ChatBubble.vue'
import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import { useAiChat } from '@/composables/useAiChat'
import { openReport } from '@/utils/fx'

const { messages, sending, send } = useAiChat()
const input = ref('')
const scroller = ref<HTMLElement | null>(null)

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
