<script setup lang="ts">
import type { HudSegment } from '@/types/hud'
import { playSound } from '@/utils/sound'

/**
 * HUD 系统灯条：等宽读数段 + 语义色 + 告警 beacon + 可点击操控。
 * 视觉样式集中在 cockpit.css（.hud-sysbar / .hud-seg-* / .hud-beacon）。
 */
defineProps<{ segments: HudSegment[] }>()
const emit = defineEmits<{ select: [key: string] }>()

function segClass(s: HudSegment): string[] {
  return [
    'hud-seg',
    s.tone ? `hud-seg-${s.tone}` : '',
    s.beacon ? 'hud-beacon' : '',
    s.action ? 'hud-seg-action' : '',
  ]
}

function onSeg(key: string) {
  emit('select', key)
  playSound('tick')
}
</script>

<template>
  <div class="hud-sysbar">
    <template v-for="s in segments" :key="s.key">
      <button
        v-if="s.action"
        type="button"
        :class="segClass(s)"
        :title="s.title"
        @click="onSeg(s.key)"
      >
        {{ s.label }}
      </button>
      <span v-else :class="segClass(s)" :title="s.title">{{ s.label }}</span>
    </template>
  </div>
</template>
