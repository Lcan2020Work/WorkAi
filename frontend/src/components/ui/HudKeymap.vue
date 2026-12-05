<script setup lang="ts">
import { COCKPIT_KEYS } from '@/composables/useCockpitKeys'

/**
 * 驾驶舱键盘操控表（KEY·MAP）：H / ? 呼出，Esc 或点遮罩关闭。
 * 仅驾驶舱挂载；标准模式不渲染，保持精致卡片零干扰。
 */
const emit = defineEmits<{ close: [] }>()
</script>

<template>
  <div class="keymap-mask" @click.self="emit('close')">
    <div class="keymap-box" role="dialog" aria-label="驾驶舱键盘操控">
      <header class="keymap-head">
        <span class="keymap-title">KEY·MAP</span>
        <span class="keymap-sub">驾驶舱键盘操控 · ESC 关闭</span>
      </header>
      <div class="keymap-grid">
        <div v-for="k in COCKPIT_KEYS" :key="k.key" class="keymap-row">
          <kbd class="keymap-key">{{ k.key }}</kbd>
          <span class="keymap-label">{{ k.label }}</span>
          <span class="keymap-desc">{{ k.desc }}</span>
        </div>
      </div>
      <footer class="keymap-foot">单键仅在驾驶舱且非输入态响应 · Ctrl+K 命令面板始终可用</footer>
    </div>
  </div>
</template>
