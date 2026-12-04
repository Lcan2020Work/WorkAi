<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

/** 桌面精灵：Electron 透明窗口内运行；浏览器打开时降级为页内预览。 */
const bridge = typeof window !== 'undefined' ? window.petBridge : undefined
const isDesktop = Boolean(bridge)
const isElectron = typeof navigator !== 'undefined' && navigator.userAgent.includes('Electron')

// Electron / file:// 下没有同源反代，直连本机后端；其余场景走相对路径或显式配置
const API_BASE =
  import.meta.env.VITE_API_BASE_URL ||
  (isElectron || (typeof location !== 'undefined' && location.protocol === 'file:')
    ? 'http://127.0.0.1:8000/api/v1'
    : '/api/v1')

const menuOpen = ref(false)
const dragging = ref(false)
const happy = ref(false)
const bubbleText = ref('')
const localPos = ref({ x: 0, y: 0 })

let bubbleTimer = 0
let statsTimer = 0
let lastPointer = { x: 0, y: 0 }
let movedPx = 0

const stageStyle = computed(() =>
  isDesktop ? undefined : { transform: `translate(${localPos.value.x}px, ${localPos.value.y}px)` },
)

function say(text: string, ms = 3800) {
  bubbleText.value = text
  window.clearTimeout(bubbleTimer)
  bubbleTimer = window.setTimeout(() => {
    bubbleText.value = ''
  }, ms)
}

async function refreshStats(greet = false) {
  try {
    // B2 切 /overview（tasks 口径）：不再读 legacy /stats/today（log_entries 口径，
    // 分母含 note 会系统性压低完成数）。精灵无 pinia，raw fetch 拆信封；
    // available:false 不带 data（§三 规则 1），降级文案不拿 0 顶替。
    const res = await fetch(`${API_BASE}/overview`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const body = (await res.json()) as {
      data?: {
        cards?: {
          done_today?: { available?: boolean; data?: { count?: number; focus_min?: number } }
          todo_open?: { available?: boolean; data?: { count?: number } }
        }
      }
    }
    const doneCard = body.data?.cards?.done_today
    const todoCard = body.data?.cards?.todo_open
    if (!doneCard?.available || !doneCard.data) {
      say('首屏快照暂时取不到，稍后自动刷新')
      return
    }
    const done = doneCard.data.count ?? 0
    const focus = doneCard.data.focus_min ?? 0
    const todo = todoCard?.available ? (todoCard.data?.count ?? 0) : null
    if (greet) {
      say(
        done
          ? `今天已完成 ${done} 件事，专注 ${focus} 分钟，继续保持！`
          : '新的一天，从一条快速记录开始吧～',
      )
    } else {
      say(`今日进度：完成 ${done} · 待办 ${todo == null ? '—' : todo} · 专注 ${focus}m`)
    }
  } catch {
    say('后端未连接：操作会进入离线队列，联网后自动同步')
  }
}

function celebrate() {
  happy.value = true
  window.setTimeout(() => {
    happy.value = false
  }, 650)
}

function onPointerDown(e: PointerEvent) {
  ;(e.target as HTMLElement).setPointerCapture?.(e.pointerId)
  dragging.value = true
  movedPx = 0
  lastPointer = { x: e.screenX, y: e.screenY }
  menuOpen.value = false
}

function onPointerMove(e: PointerEvent) {
  if (!dragging.value) return
  const dx = e.screenX - lastPointer.x
  const dy = e.screenY - lastPointer.y
  lastPointer = { x: e.screenX, y: e.screenY }
  movedPx += Math.abs(dx) + Math.abs(dy)
  if (movedPx < 4) return
  if (bridge) {
    bridge.move(dx, dy)
  } else {
    localPos.value = { x: localPos.value.x + dx, y: localPos.value.y + dy }
  }
}

function onPointerUp() {
  dragging.value = false
  if (movedPx < 4) {
    menuOpen.value = !menuOpen.value
  } else {
    celebrate()
    say('位置已更新，随时待命！', 1800)
  }
}

function act(name: string) {
  menuOpen.value = false
  if (name === 'open-main') {
    bridge?.action('open-main')
    celebrate()
    say('已为你打开主界面', 2000)
  } else if (name === 'refresh') {
    void refreshStats()
  } else if (name === 'hide-pet') {
    bridge?.action('hide-pet')
  } else if (name === 'quit') {
    bridge?.action('quit')
  }
}

onMounted(() => {
  void refreshStats(true)
  statsTimer = window.setInterval(() => void refreshStats(), 60000)
})

onBeforeUnmount(() => {
  window.clearTimeout(bubbleTimer)
  window.clearInterval(statsTimer)
})
</script>

<template>
  <div class="pet-stage" :style="stageStyle">
    <Transition name="bubble-fade">
      <div v-if="bubbleText" class="pet-bubble">{{ bubbleText }}</div>
    </Transition>

    <div v-if="menuOpen" class="pet-menu">
      <button type="button" @click="act('open-main')">🖥️ 打开主界面</button>
      <button type="button" @click="act('refresh')">🔄 刷新今日进度</button>
      <button v-if="isDesktop" type="button" @click="act('hide-pet')">👻 隐藏精灵</button>
      <button v-if="isDesktop" type="button" class="danger" @click="act('quit')">
        ✕ 退出桌面精灵
      </button>
    </div>

    <div
      class="pet-orb"
      :class="{ dragging, happy }"
      role="button"
      tabindex="0"
      aria-label="WorkAi 桌面精灵"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
      @keydown.enter="menuOpen = !menuOpen"
    >
      <span class="pet-spark s1"></span>
      <span class="pet-spark s2"></span>
      <span class="pet-spark s3"></span>
      <div class="pet-core">
        <div class="pet-face">
          <span class="pet-eye left"></span>
          <span class="pet-eye right"></span>
          <span class="pet-mouth"></span>
        </div>
      </div>
    </div>

    <div v-if="!isDesktop" class="pet-hint">浏览器预览 · 桌面拖拽需通过 Electron 启动</div>
  </div>
</template>
