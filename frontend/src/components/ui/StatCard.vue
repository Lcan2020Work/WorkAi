<script setup lang="ts">
import GlassCard from './GlassCard.vue'

defineProps<{ label: string; value: number | string; icon: string; tone?: string }>()
</script>

<template>
  <GlassCard :level="2" hover>
    <div class="flex items-center justify-between gap-4 p-5">
      <div class="min-w-0">
        <div class="stat-label">{{ label }}</div>
        <div class="stat-value mt-1">{{ value }}</div>
      </div>
      <div class="stat-icon shrink-0" :style="tone ? { color: `var(--${tone})` } : undefined">
        <span class="text-lg font-bold">{{ icon }}</span>
      </div>
    </div>
  </GlassCard>
</template>
