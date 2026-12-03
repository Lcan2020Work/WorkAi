<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

import type { AlertHistoryEntry } from '@/stores/alerts'
import { playSound } from '@/utils/sound'

/**
 * 告警历史回放（ALERT·LOG）：最近 50 条 raised/cleared 记录，逐条回放
 * （alert 音 + 顶部预览灯条 2.2s），支持清空。Esc / 点遮罩关闭。
 */
defineProps<{ entries: AlertHistoryEntry[] }>()
const emit = defineEmits<{ close: []; clear: [] }>()

const preview = ref<AlertHistoryEntry | null>(null)
let timer: number | undefined

function clock(ts: number): string {
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function replay(e: AlertHistoryEntry) {
  preview.value = e
  playSound('alert')
  window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    preview.value = null
  }, 2200)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') emit('close')
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="alertlog-mask" @click.self="emit('close')">
    <div class="alertlog-box" role="dialog" aria-label="告警历史回放">
      <header class="alertlog-head">
        <span class="alertlog-title">ALERT·LOG</span>
        <span class="alertlog-sub">MASTER·CAUTION 告警历史 · ESC 关闭</span>
      </header>

      <div v-if="preview" class="alertlog-preview" role="status">
        <span class="alertlog-preview-lamp hud-beacon"></span>
        <span class="alertlog-preview-label">REPLAY · {{ preview.label }}</span>
        <span class="alertlog-preview-change" :data-change="preview.change">
          {{ preview.change === 'raised' ? 'RAISED' : 'CLEARED' }}
        </span>
      </div>

      <div v-if="entries.length" class="alertlog-list">
        <div v-for="e in entries" :key="e.id" class="alertlog-row">
          <span class="alertlog-time">{{ clock(e.ts) }}</span>
          <span class="alertlog-label">{{ e.label }}</span>
          <span class="alertlog-change" :data-change="e.change">
            {{ e.change === 'raised' ? 'RAISED' : 'CLEARED' }}
          </span>
          <button
            type="button"
            class="alertlog-replay"
            title="回放该告警（声音 + 预览）"
            @click="replay(e)"
          >
            ▶ 回放
          </button>
        </div>
      </div>
      <div v-else class="alertlog-empty">暂无告警历史 · 断链 / 失败 / 冲突事件会记录在这里</div>

      <footer class="alertlog-foot">
        <button type="button" class="alertlog-clear" @click="emit('clear')">清空历史</button>
        <span>仅保存最近 50 条 · 本机持久化</span>
      </footer>
    </div>
  </div>
</template>