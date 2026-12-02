/**
 * 指针跟随 3D 倾斜 + 聚光灯高光。
 * - rotateX/Y 由 gsap.quickTo 平滑驱动（max 默认 4°，传 0 只做聚光灯）
 * - --spot-x / --spot-y 写入元素 CSS 变量，供 .card-spotlight 渲染
 * 触屏 / off 级自动禁用；卸载时还原 transform 与变量。
 */
import { onBeforeUnmount, onMounted, type Ref } from 'vue'

import { getFxTier, gsap, hasFinePointer } from '@/utils/motion'

export function useTilt(el: Ref<HTMLElement | null | undefined>, max = 4) {
  let cleanup: (() => void) | undefined

  onMounted(() => {
    const node = el.value
    if (!node || getFxTier() === 'off' || !hasFinePointer()) return

    gsap.set(node, { transformPerspective: 800 })
    const rotX = gsap.quickTo(node, 'rotationX', { duration: 0.4, ease: 'power2.out' })
    const rotY = gsap.quickTo(node, 'rotationY', { duration: 0.4, ease: 'power2.out' })

    function onMove(e: PointerEvent) {
      const rect = node!.getBoundingClientRect()
      const px = (e.clientX - rect.left) / rect.width
      const py = (e.clientY - rect.top) / rect.height
      node!.style.setProperty('--spot-x', `${(px * 100).toFixed(1)}%`)
      node!.style.setProperty('--spot-y', `${(py * 100).toFixed(1)}%`)
      if (max > 0) {
        rotX((0.5 - py) * max * 2)
        rotY((px - 0.5) * max * 2)
      }
    }

    function onLeave() {
      if (max > 0) {
        rotX(0)
        rotY(0)
      }
    }

    node.addEventListener('pointermove', onMove)
    node.addEventListener('pointerleave', onLeave)
    cleanup = () => {
      node.removeEventListener('pointermove', onMove)
      node.removeEventListener('pointerleave', onLeave)
      gsap.killTweensOf(node)
      gsap.set(node, { clearProps: 'transform,transformPerspective' })
    }
  })

  onBeforeUnmount(() => cleanup?.())
}
