<script setup lang="ts">
import { onMounted, ref } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { fetchBriefing } from '@/api/ai'
import type { ChatSource } from '@/types/chat'
import { speak, stopSpeaking } from '@/utils/speech'

const content = ref('')
const source = ref<ChatSource | ''>('')
const loading = ref(false)
const speaking = ref(false)

async function load() {
  loading.value = true
  try {
    const result = await fetchBriefing()
    content.value = result.content
    source.value = result.source
  } catch {
    content.value = '简报获取失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

function toggleSpeak() {
  if (speaking.value) {
    stopSpeaking()
    speaking.value = false
    return
  }
  speaking.value = speak(content.value)
}

onMounted(load)
</script>

<template>
  <GlassCard :level="2" class="briefing-card relative overflow-hidden p-5">
    <div class="mb-3 flex items-center gap-3">
      <span class="briefing-spark" aria-hidden="true">✦</span>
      <h3 class="m-0 flex-1 text-base font-semibold">AI 晨间简报</h3>
      <span v-if="source" class="proj-chip">{{ source === 'model' ? '模型生成' : '本地规则' }}</span>
      <button class="btn-glow btn-ghost btn-sm" type="button" :disabled="loading" @click="load">
        换一份
      </button>
      <button
        v-if="content"
        class="btn-glow btn-ghost btn-sm"
        type="button"
        @click="toggleSpeak"
      >
        {{ speaking ? '停止朗读' : '朗读' }}
      </button>
    </div>

    <Skeleton v-if="loading" height="64px" />
    <p v-else class="briefing-text m-0">{{ content }}</p>
  </GlassCard>
</template>
