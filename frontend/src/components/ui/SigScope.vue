<script setup lang="ts">
import { computed } from 'vue'

import type { ScopeItem } from '@/types/hud'
import { playSound } from '@/utils/sound'

/**
 * 信号示波镜：conic 扫掠 + 双同心环 + 状态 blip（方位均布、尺寸随数量）。
 * 驾驶舱仪表语言跨页复用：总览/日志/工作流/模板中心。
 */
const props = withDefaults(defineProps<{ items: ScopeItem[]; label?: string }>(), {
  label: 'SIG·SCOPE',
})
const emit = defineEmits<{ select: [key: string] }>()

function onBlip(key: string) {
  emit('select', key)
  playSound('tick')
}

const blips = computed(() =>
  props.items.map((it, i) => {
    const deg = -90 + (i * 360) / Math.max(props.items.length, 1)
    const rad = (deg * Math.PI) / 180
    return {
      ...it,
      x: 50 + Math.cos(rad) * 34,
      y: 50 + Math.sin(rad) * 34,
      size: 6 + Math.min(it.count, 6) * 1.5,
    }
  }),
)
</script>

<template>
  <div class="deck-scope" :aria-label="label">
    <span class="scope-sweep" aria-hidden="true"></span>
    <span class="scope-ring scope-ring-1" aria-hidden="true"></span>
    <span class="scope-ring scope-ring-2" aria-hidden="true"></span>
    <button
      v-for="b in blips"
      :key="b.key"
      type="button"
      :class="[
        'scope-blip',
        `tone-${b.tone}`,
        { 'scope-blip-hot': b.tone === 'danger' && b.count > 0 },
      ]"
      :style="{ left: `${b.x}%`, top: `${b.y}%`, width: `${b.size}px`, height: `${b.size}px` }"
      :title="`${b.label} ${b.count}`"
      @click="onBlip(b.key)"
    ></button>
    <span class="scope-label">{{ label }}</span>
  </div>
</template>
