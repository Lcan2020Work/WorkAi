<script setup lang="ts">
import type { LogType } from '@/types/log'
import { LOG_TYPE_META } from '@/utils/logMeta'

defineProps<{ type: LogType }>()
</script>

<template>
  <span :class="['status-badge', `tone-${LOG_TYPE_META[type].tone}`]">
    <span aria-hidden="true">{{ LOG_TYPE_META[type].icon }}</span>
    {{ LOG_TYPE_META[type].label }}
  </span>
</template>
