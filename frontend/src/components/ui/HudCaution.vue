<script setup lang="ts">
import type { CockpitAlert } from '@/composables/useCockpitAlerts'

/**
 * 主告警条（MASTER·CAUTION）：驾驶舱跨页置顶，告警灯呼吸 + 逐条可点落地处理。
 * 仅 cockpit 且有告警时渲染；标准模式零干扰。
 */
defineProps<{ alerts: CockpitAlert[] }>()
const emit = defineEmits<{ select: [key: string] }>()
</script>

<template>
  <div class="caution-bar" role="alert">
    <span class="caution-master hud-beacon">MASTER·CAUTION</span>
    <button
      v-for="a in alerts"
      :key="a.key"
      type="button"
      class="caution-chip"
      :title="a.action === 'sync' ? '点击立即同步' : '打开同步面板处理'"
      @click="emit('select', a.key)"
    >
      {{ a.label }}
    </button>
    <span class="caution-hint">点击告警灯直达处理</span>
  </div>
</template>