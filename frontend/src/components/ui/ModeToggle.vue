<script setup lang="ts">
import { useViewMode } from '@/composables/useViewMode'
import { getFxTier, gsap } from '@/utils/motion'

const { mode, toggle } = useViewMode()

/** 切换微交互：按钮回弹 + 图标旋转，off 级跳过。 */
function onToggle(e: MouseEvent) {
  const btn = e.currentTarget as HTMLElement
  if (getFxTier() !== 'off') {
    gsap.fromTo(btn, { scale: 0.9 }, { scale: 1, duration: 0.35, ease: 'back.out(3)' })
    const icon = btn.querySelector('svg')
    if (icon) gsap.fromTo(icon, { rotate: -90 }, { rotate: 0, duration: 0.4, ease: 'power3.out' })
  }
  toggle()
}
</script>

<template>
  <button
    :class="['btn-glow', 'btn-ghost', 'btn-sm', 'mode-toggle', { active: mode === 'cockpit' }]"
    type="button"
    :title="mode === 'cockpit' ? '切换到标准模式' : '切换到驾驶舱模式'"
    @click="onToggle"
  >
    <!-- 驾驶舱：雷达准星 -->
    <svg
      v-if="mode === 'cockpit'"
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="8" />
      <circle cx="12" cy="12" r="3.4" />
      <path d="M12 1.5v3.2M12 19.3v3.2M1.5 12h3.2M19.3 12h3.2" />
    </svg>
    <!-- 标准：布局方格 -->
    <svg
      v-else
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="3" width="7.5" height="7.5" rx="1.5" />
      <rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5" />
      <rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5" />
      <rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5" />
    </svg>
    {{ mode === 'cockpit' ? '驾驶舱' : '标准' }}
  </button>
</template>
