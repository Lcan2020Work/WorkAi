<script setup lang="ts">
withDefaults(defineProps<{ width?: string; height?: string }>(), {
  width: '100%',
  height: '16px',
})
</script>

<template>
  <div class="skeleton" :style="{ width, height }"></div>
</template>
