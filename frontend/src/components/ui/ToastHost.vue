<script setup lang="ts">
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()

const toneClass = {
  success: 'tone-emerald',
  danger: 'tone-rose',
  info: 'tone-cyan',
  warning: 'tone-amber',
} as const
</script>

<template>
  <div class="toast-host">
    <div
      v-for="t in toast.toasts"
      :key="t.id"
      :class="['toast-item', 'glass-3', toneClass[t.tone]]"
    >
      {{ t.message }}
    </div>
  </div>
</template>
