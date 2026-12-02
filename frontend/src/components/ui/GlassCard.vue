<script setup lang="ts">
import { ref } from 'vue'

import { useTilt } from '@/composables/useTilt'

const props = withDefaults(defineProps<{ level?: 1 | 2 | 3; hover?: boolean; tilt?: boolean }>(), {
  level: 2,
  hover: false,
  tilt: false,
})

const root = ref<HTMLElement | null>(null)
// tilt=false 时仍跟踪聚光灯高光（max=0 不做旋转）
useTilt(root, props.tilt ? 4 : 0)

defineExpose({ el: root })
</script>

<template>
  <div ref="root" :class="[`glass-${level}`, { 'glass-hover': hover }]">
    <span class="card-spotlight" aria-hidden="true"></span>
    <slot />
  </div>
</template>
