import { onScopeDispose, ref, watch, type Ref } from 'vue'

import { getFxTier, gsap } from '@/utils/motion'

/** 数字滚动动画：GSAP 缓动 + snap 取整；off 级直接赋值。 */
export function useCountUp(target: Ref<number>, duration = 700): Ref<number> {
  const display = ref(0)
  const state = { v: 0 }

  watch(
    target,
    (to) => {
      if (getFxTier() === 'off') {
        state.v = to
        display.value = to
        return
      }
      gsap.to(state, {
        v: to,
        duration: duration / 1000,
        ease: 'power3.out',
        overwrite: true,
        onUpdate: () => {
          display.value = Math.round(state.v)
        },
      })
    },
    { immediate: true },
  )

  onScopeDispose(() => gsap.killTweensOf(state))

  return display
}
