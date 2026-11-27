<script setup lang="ts">
import type { ChatMessage } from '@/types/chat'

defineProps<{ message: ChatMessage; pending?: boolean }>()
</script>

<template>
  <div :class="['flex items-end gap-3', message.role === 'user' ? 'flex-row-reverse' : '']">
    <span v-if="message.role === 'assistant'" class="glow-orb h-8 w-8 shrink-0 text-xs font-bold">
      AI
    </span>
    <div :class="['chat-bubble', message.role, { 'typing-cursor': pending }]">
      {{ message.content }}
      <span v-if="message.source === 'mock'" class="mt-2 block text-[11px] chat-source">
        本地规则分析
      </span>
    </div>
  </div>
</template>
