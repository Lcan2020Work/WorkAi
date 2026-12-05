import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ViewMode = 'cockpit' | 'normal'

const STORAGE_KEY = 'workai:view-mode'

/** 模式切换广播：常驻组件（three.js 背景 / GSAP 编排）即时响应。 */
export const VIEW_MODE_EVENT = 'workai:view-mode'

export const useViewModeStore = defineStore('viewMode', () => {
  const mode = ref<ViewMode>('cockpit')

  function apply() {
    document.documentElement.dataset.mode = mode.value
  }

  function init() {
    const saved = localStorage.getItem(STORAGE_KEY)
    mode.value = saved === 'normal' ? 'normal' : 'cockpit'
    apply()
  }

  function setMode(next: ViewMode) {
    if (next === mode.value) return
    mode.value = next
    localStorage.setItem(STORAGE_KEY, next)
    apply()
    window.dispatchEvent(new CustomEvent(VIEW_MODE_EVENT, { detail: { mode: next } }))
  }

  function toggle() {
    setMode(mode.value === 'cockpit' ? 'normal' : 'cockpit')
  }

  return { mode, init, setMode, toggle }
})
