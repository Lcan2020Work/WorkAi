/**
 * GSAP 入场编排：替代 CSS .stagger-in 的页面级 reveal。
 * 在容器内收集 [data-reveal] 元素，fade + rise + blur 消除 + stagger；
 * scroll=true 时每个元素进入视口才播放（ScrollTrigger）。
 * 容器需标记 data-reveal-root，嵌套子作用域的元素由子作用域自己编排。
 * off 级直接静止显示；卸载时 revert 清理，避免残留 inline 样式。
 */
import { onBeforeUnmount, onMounted, type Ref } from 'vue'

import { DUR, EASE_OUT, getFxTier, gsap } from '@/utils/motion'

interface RevealOptions {
  stagger?: number
  y?: number
  delay?: number
  scroll?: boolean
}

export function useReveal(scope: Ref<HTMLElement | null | undefined>, options: RevealOptions = {}) {
  const { stagger = DUR.stagger, y = 18, delay = 0, scroll = false } = options
  let ctx: gsap.Context | undefined

  onMounted(() => {
    const tier = getFxTier()
    if (tier === 'off' || !scope.value) return
    ctx = gsap.context(() => {
      const targets = gsap.utils
        .toArray<HTMLElement>('[data-reveal]', scope.value!)
        .filter((el) => el.closest('[data-reveal-root]') === scope.value)
      if (!targets.length) return
      const from: gsap.TweenVars = { opacity: 0, y }
      // blur 消除只在 full 级启用，低性能设备省一层滤镜合成
      if (tier === 'full') from.filter = 'blur(6px)'
      if (scroll) {
        targets.forEach((el, i) => {
          gsap.from(el, {
            ...from,
            duration: DUR.enter,
            ease: EASE_OUT,
            delay: delay + (i % 4) * stagger,
            clearProps: 'opacity,transform,filter',
            scrollTrigger: { trigger: el, start: 'top 92%', once: true },
          })
        })
      } else {
        gsap.from(targets, {
          ...from,
          duration: DUR.enter,
          ease: EASE_OUT,
          delay,
          stagger,
          clearProps: 'opacity,transform,filter',
        })
      }
    }, scope.value)
  })

  onBeforeUnmount(() => ctx?.revert())
}
