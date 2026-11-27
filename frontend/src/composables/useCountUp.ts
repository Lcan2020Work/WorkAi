import { ref, watch, type Ref } from 'vue'

/** 数字滚动动画：统计卡数值变化时缓动过渡。 */
export function useCountUp(target: Ref<number>, duration = 700): Ref<number> {
  const display = ref(0)
  let raf = 0

  watch(
    target,
    (to) => {
      const from = display.value
      if (from === to) return
      const start = performance.now()
      cancelAnimationFrame(raf)
      const step = (now: number) => {
        const p = Math.min(1, (now - start) / duration)
        const eased = 1 - Math.pow(1 - p, 3)
        display.value = Math.round(from + (to - from) * eased)
        if (p < 1) raf = requestAnimationFrame(step)
      }
      raf = requestAnimationFrame(step)
    },
    { immediate: true },
  )

  return display
}
