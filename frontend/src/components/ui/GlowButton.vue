<script setup lang="ts">
withDefaults(
  defineProps<{
    variant?: 'primary' | 'ghost' | 'danger'
    loading?: boolean
    type?: 'button' | 'submit'
  }>(),
  { variant: 'primary', loading: false, type: 'button' },
)
</script>

<template>
  <button :type="type" :class="['btn-glow', `btn-${variant}`]" :disabled="loading">
    <span v-if="loading" class="btn-spinner"></span>
    <slot />
  </button>
</template>
