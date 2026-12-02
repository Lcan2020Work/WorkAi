/**
 * 全站动画基础设施：GSAP 注册、三级特效判级、统一缓动/时长规范。
 *
 * 特效等级（ADR：视觉升级选型）：
 * - full：three.js 粒子背景 + GSAP 全量编排
 * - lite：GSAP 编排 + CSS Aurora 背景（低性能设备 / 无 WebGL）
 * - off ：纯静态 CSS（prefers-reduced-motion 或手动关闭）
 * 手动覆盖存 localStorage，切换时广播事件供常驻组件（粒子背景）即时响应。
 */
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

gsap.registerPlugin(ScrollTrigger)

export { gsap, ScrollTrigger }

export type FxTier = 'full' | 'lite' | 'off'
export type FxTierSetting = FxTier | 'auto'

export const FX_TIER_EVENT = 'workai:fx-tier'
const FX_STORAGE_KEY = 'workai:fx-tier'

/** 统一缓动与时长规范：入场 0.6s / 微交互 0.25s / 路由 0.35s / stagger 0.06s */
export const EASE_OUT = 'power3.out'
export const EASE_EXPO = 'expo.out'
export const DUR = { enter: 0.6, micro: 0.25, route: 0.35, stagger: 0.06 } as const

export function prefersReducedMotion(): boolean {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** 精确指针（鼠标）才启用 tilt/聚光灯，触屏直接跳过。 */
export function hasFinePointer(): boolean {
  return window.matchMedia('(hover: hover) and (pointer: fine)').matches
}

let webglOk: boolean | null = null
function webglAvailable(): boolean {
  if (webglOk !== null) return webglOk
  try {
    const canvas = document.createElement('canvas')
    webglOk = Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'))
  } catch {
    webglOk = false
  }
  return webglOk
}

function autoTier(): FxTier {
  if (prefersReducedMotion()) return 'off'
  const nav = navigator as Navigator & { deviceMemory?: number }
  const cores = nav.hardwareConcurrency ?? 4
  const memory = nav.deviceMemory ?? 8
  if (cores <= 4 || memory <= 4 || !webglAvailable()) return 'lite'
  return 'full'
}

let cachedAuto: FxTier | null = null

export function getFxTierSetting(): FxTierSetting {
  const raw = localStorage.getItem(FX_STORAGE_KEY)
  return raw === 'full' || raw === 'lite' || raw === 'off' ? raw : 'auto'
}

export function getFxTier(): FxTier {
  const setting = getFxTierSetting()
  if (setting !== 'auto') return setting
  cachedAuto ??= autoTier()
  return cachedAuto
}

export function setFxTier(setting: FxTierSetting) {
  if (setting === 'auto') localStorage.removeItem(FX_STORAGE_KEY)
  else localStorage.setItem(FX_STORAGE_KEY, setting)
  applyFxAttr()
  window.dispatchEvent(new CustomEvent(FX_TIER_EVENT, { detail: { tier: getFxTier() } }))
}

/** html[data-fx] 供 CSS 兜底：off 级静止所有装饰动画。 */
export function applyFxAttr() {
  document.documentElement.dataset.fx = getFxTier()
}

/* ---------- 路由过渡（Transition JS 钩子） ---------- */

export function pageEnter(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  gsap.fromTo(
    el,
    { opacity: 0, y: 14 },
    {
      opacity: 1,
      y: 0,
      duration: DUR.route,
      ease: EASE_OUT,
      clearProps: 'opacity,transform',
      onComplete: done,
    },
  )
}

export function pageLeave(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  gsap.to(el, { opacity: 0, y: -8, duration: 0.18, ease: 'power1.in', onComplete: done })
}

/* ---------- 视图切换交叉淡入（列表/看板/时间轴） ---------- */

export function fadeEnter(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  gsap.fromTo(
    el,
    { opacity: 0, y: 8 },
    {
      opacity: 1,
      y: 0,
      duration: DUR.micro,
      ease: EASE_OUT,
      clearProps: 'opacity,transform',
      onComplete: done,
    },
  )
}

export function fadeLeave(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  gsap.to(el, { opacity: 0, duration: 0.15, ease: 'power1.in', onComplete: done })
}

/* ---------- 弹窗过渡：遮罩渐显 + 面板 scale 0.96→1 ---------- */

export function modalEnter(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  const panel = el.firstElementChild
  const tl = gsap.timeline({ onComplete: done })
  tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: DUR.micro, ease: 'power1.out' })
  if (panel) {
    tl.fromTo(
      panel,
      { opacity: 0, scale: 0.96, y: 10 },
      {
        opacity: 1,
        scale: 1,
        y: 0,
        duration: 0.32,
        ease: EASE_OUT,
        clearProps: 'opacity,transform',
      },
      '<0.04',
    )
  }
}

export function modalLeave(el: Element, done: () => void) {
  if (getFxTier() === 'off') return done()
  const panel = el.firstElementChild
  const tl = gsap.timeline({ onComplete: done })
  if (panel) tl.to(panel, { opacity: 0, scale: 0.97, y: 6, duration: 0.18, ease: 'power1.in' }, 0)
  tl.to(el, { opacity: 0, duration: 0.2, ease: 'power1.in' }, 0.02)
}
