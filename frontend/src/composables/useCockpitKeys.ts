import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import { KEYMAP_OPEN_EVENT, SYNC_OPEN_EVENT, openAlertLog } from '@/utils/fx'
import { getFxTier, setFxTier } from '@/utils/motion'
import { cycleVolume, playSound, volumeToast } from '@/utils/sound'

/** 驾驶舱键盘操控表条目：键位 / 仪表语义 / 动作说明。 */
export interface CockpitKey {
  key: string
  label: string
  desc: string
}

export const COCKPIT_KEYS: CockpitKey[] = [
  { key: 'S', label: 'SYNC', desc: '立即下达同步指令' },
  { key: 'F', label: 'FX', desc: '循环特效级 FULL→LITE→OFF' },
  { key: 'O', label: 'OUTBOX', desc: '打开同步面板' },
  { key: 'D', label: 'DECK', desc: '回工作总览甲板' },
  { key: 'T', label: 'TASKS', desc: '今日任务' },
  { key: 'W', label: 'FLOW', desc: '自动化规则' },
  { key: 'A', label: 'AI', desc: 'AI 工作助手' },
  { key: 'C', label: 'CONFIG', desc: '设置中心 / 模板中心' },
  { key: 'H', label: 'KEYS', desc: '开 / 关本表（? 同效）' },
  { key: 'M', label: 'SOUND', desc: '音量档位循环 OFF → 1/3 → 2/3 → 3/3' },
  { key: 'L', label: 'LOG', desc: '告警历史：←/→ 筛选 · Enter 回放' },
  { key: '1/2/3', label: 'VIEW', desc: '日志页：列表 / 看板 / 时间轴' },
  { key: 'X', label: 'FILTER', desc: '日志页：清空全部筛选' },
  { key: 'N', label: 'NEW', desc: '工作流页：重置新建规则表单' },
  { key: 'R', label: 'REFRESH', desc: '工作流页：刷新规则与历史' },
  { key: 'Esc', label: 'CLOSE', desc: '关闭键盘操控表' },
]

/** 单键守卫：修饰键 / 输入态 / 自检与模态期间不抢键（模式判定由调用方负责）。 */
export function cockpitKeyAllowed(e: KeyboardEvent): boolean {
  if (e.ctrlKey || e.metaKey || e.altKey) return false
  if (e.shiftKey && e.key !== '?') return false
  const el = e.target as HTMLElement | null
  if (
    el &&
    el.tagName &&
    (el.tagName === 'INPUT' ||
      el.tagName === 'TEXTAREA' ||
      el.tagName === 'SELECT' ||
      el.isContentEditable)
  )
    return false
  if (document.querySelector('.boot-mask, .modal-mask, .alertlog-mask')) return false
  return true
}

/**
 * 页级键盘操控：与全局单键同一套守卫，键位不与全局表冲突。
 * 命中即执行 + tick 音效；未命中不拦截，交还全局 handler。
 */
export function usePageKeys(map: Record<string, () => void>) {
  const { mode } = useViewMode()

  function onKey(e: KeyboardEvent) {
    if (mode.value !== 'cockpit') return
    if (e.key === 'Escape') return
    if (!cockpitKeyAllowed(e)) return
    const fn = map[e.key.toLowerCase()]
    if (!fn) return
    fn()
    playSound('tick')
    e.preventDefault()
  }

  onMounted(() => window.addEventListener('keydown', onKey))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
}

/**
 * 驾驶舱键盘操控：单键直达灯条同款动作与舱内导航。
 * 仅 cockpit 模式响应；输入态 / 修饰键 / 自检与模态期间不抢键；
 * Ctrl+K 命令面板等组合键完全不受影响。
 */
export function useCockpitKeys() {
  const router = useRouter()
  const offline = useOfflineStore()
  const toast = useToastStore()
  const { mode } = useViewMode()
  const keymapOpen = ref(false)

  function isTyping(target: EventTarget | null): boolean {
    const el = target as HTMLElement | null
    if (!el || !el.tagName) return false
    return (
      el.tagName === 'INPUT' ||
      el.tagName === 'TEXTAREA' ||
      el.tagName === 'SELECT' ||
      el.isContentEditable
    )
  }

  function onKey(e: KeyboardEvent) {
    if (mode.value !== 'cockpit') return
    if (e.ctrlKey || e.metaKey || e.altKey) return
    if (e.shiftKey && e.key !== '?') return
    if (isTyping(e.target)) return
    if (e.key === 'Escape') {
      keymapOpen.value = false
      return
    }
    // 自检上电 / 模态弹窗 / 告警历史面板期间不抢单键（与 cockpitKeyAllowed 对齐）
    if (document.querySelector('.boot-mask, .modal-mask, .alertlog-mask')) return
    const k = e.key.toLowerCase()
    if (k === 's') {
      void offline.flush(true).then(() => offline.refreshState())
      toast.push('同步指令已下达 · S', 'info')
      playSound('confirm')
    } else if (k === 'f') {
      const cur = getFxTier()
      const next = cur === 'full' ? 'lite' : cur === 'lite' ? 'off' : 'full'
      setFxTier(next)
      toast.push(`特效级已切换 ${next.toUpperCase()} · F`, 'info')
      playSound('toggle')
    } else if (k === 'o') {
      window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
      playSound('open')
    } else if (k === 'm') {
      const level = cycleVolume()
      toast.push(volumeToast(level), 'info')
      if (level > 0) playSound('toggle')
    } else if (k === 'l') {
      openAlertLog()
      playSound('open')
    } else if (k === 'd') {
      void router.push('/overview')
      playSound('tick')
    } else if (k === 't') {
      void router.push('/tasks/today')
      playSound('tick')
    } else if (k === 'w') {
      void router.push('/automation')
      playSound('tick')
    } else if (k === 'a') {
      void router.push('/assistant')
      playSound('tick')
    } else if (k === 'c') {
      void router.push('/settings')
      playSound('tick')
    } else if (k === 'h' || e.key === '?') {
      keymapOpen.value = !keymapOpen.value
      playSound('open')
    } else {
      return
    }
    e.preventDefault()
  }

  function onOpen() {
    keymapOpen.value = true
  }

  onMounted(() => {
    window.addEventListener('keydown', onKey)
    window.addEventListener(KEYMAP_OPEN_EVENT, onOpen)
  })
  onBeforeUnmount(() => {
    window.removeEventListener('keydown', onKey)
    window.removeEventListener(KEYMAP_OPEN_EVENT, onOpen)
  })

  return { keymapOpen }
}
