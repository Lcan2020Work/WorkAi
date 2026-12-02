<script setup lang="ts">
import { ref, watch } from 'vue'

import { getFxTier, gsap } from '@/utils/motion'

import GlassCard from './GlassCard.vue'

const props = defineProps<{ label: string; value: number | string; icon: string; tone?: string }>()

const card = ref<InstanceType<typeof GlassCard> | null>(null)
const iconEl = ref<HTMLElement | null>(null)

/** 数值变化：图标弹跳 + 卡片边缘流光一闪 */
watch(
  () => props.value,
  () => {
    if (getFxTier() === 'off') return
    const el = card.value?.el
    if (iconEl.value) {
      gsap.fromTo(
        iconEl.value,
        { scale: 1.18 },
        { scale: 1, duration: 0.45, ease: 'back.out(2.5)' },
      )
    }
    if (el) {
      gsap.fromTo(
        el,
        { boxShadow: '0 0 0 1.5px var(--glow-primary), 0 0 26px var(--glow-primary)' },
        {
          boxShadow: '0 0 0 0px var(--glow-primary), 0 0 0px var(--glow-primary)',
          duration: 0.9,
          ease: 'power2.out',
          clearProps: 'boxShadow',
        },
      )
    }
  },
)
</script>

<template>
  <GlassCard ref="card" :level="2" hover tilt>
    <div class="flex items-center justify-between gap-3 p-4">
      <div class="min-w-0">
        <div class="stat-label">{{ label }}</div>
        <div class="stat-value mt-1">{{ value }}</div>
      </div>
      <div
        ref="iconEl"
        class="stat-icon shrink-0"
        :style="tone ? { color: `var(--${tone})` } : undefined"
      >
        <span class="text-lg font-bold">{{ icon }}</span>
      </div>
    </div>
  </GlassCard>
</template>
