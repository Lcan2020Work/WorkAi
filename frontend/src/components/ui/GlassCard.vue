<script setup lang="ts">
withDefaults(defineProps<{ level?: 1 | 2 | 3; hover?: boolean }>(), { level: 2, hover: false })
</script>

<template>
  <div :class="[`glass-${level}`, { 'glass-hover': hover }]">
    <slot />
  </div>
</template>
