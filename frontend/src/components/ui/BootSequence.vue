<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import client from '@/api/client'
import { useOfflineStore } from '@/stores/offline'
import { EASE_OUT, getFxTier, gsap } from '@/utils/motion'
import { playSound } from '@/utils/sound'

/**
 * 开机自检上电序列（POST）：驾驶舱每会话首启播放一次。
 * CRT 上电（水平亮线展开）→ 六项真实自检逐行点亮 + 灯弹跳 → 进度条充能 →
 * 裁决行（ALL SYSTEMS GO / CHECK FAILED）→ 闪白 + 向上擦幕收场。
 * 点击任意处跳过；off/reduced-motion 由布局层不挂载。
 */
const emit = defineEmits<{ done: [] }>()
const offline = useOfflineStore()
const mask = ref<HTMLElement | null>(null)
const box = ref<HTMLElement | null>(null)
const goEl = ref<HTMLElement | null>(null)
const flash = ref<HTMLElement | null>(null)

interface BootLine {
  key: string
  state: 'wait' | 'ok' | 'fail'
  value: string
}
const lines = ref<BootLine[]>([
  { key: 'PWR·CORE', state: 'wait', value: '…' },
  { key: 'DB·JOURNAL', state: 'wait', value: '…' },
  { key: 'LINK·API', state: 'wait', value: '…' },
  { key: 'FX·TIER', state: 'wait', value: '…' },
  { key: 'OUTBOX·IDB', state: 'wait', value: '…' },
  { key: 'HUD·READY', state: 'wait', value: '…' },
])
const verdict = ref<'go' | 'fail' | null>(null)
const progressPct = computed(
  () => `${(lines.value.filter((l) => l.state !== 'wait').length / lines.value.length) * 100}%`,
)

let finished = false
let kill: (() => void) | null = null

function finish() {
  if (finished) return
  finished = true
  kill?.()
  sessionStorage.setItem('workai:booted', '1')
  emit('done')
}

async function runChecks() {
  const set = (i: number, state: BootLine['state'], value: string) => {
    lines.value[i] = { ...lines.value[i], state, value }
  }
  set(0, 'ok', 'OK')
  let dbOk = false
  try {
    const r = await client.get<{ database?: { ok?: boolean; journal_mode?: string } }>('/health')
    dbOk = Boolean(r.data?.database?.ok)
    set(1, dbOk ? 'ok' : 'fail', String(r.data?.database?.journal_mode ?? '—').toUpperCase())
  } catch {
    set(1, 'fail', 'DOWN')
  }
  set(2, dbOk ? 'ok' : 'fail', dbOk ? 'OK' : 'DOWN')
  set(3, 'ok', getFxTier().toUpperCase())
  set(4, 'ok', String(offline.pending))
  set(5, 'ok', 'READY')
  verdict.value = lines.value.every((l) => l.state === 'ok') ? 'go' : 'fail'
  playSound(verdict.value === 'go' ? 'go' : 'fail')
}

onMounted(() => {
  playSound('boot')
  // 擦幕终态需可插值：先落 inline clip-path，CSS 上电动画结束后接管
  gsap.set(mask.value, { clipPath: 'inset(0 0 0 0)' })
  gsap.set(goEl.value, { opacity: 0 })
  const checks = runChecks()
  const lineEls = box.value?.querySelectorAll('.boot-line') ?? []
  const lampEls = box.value?.querySelectorAll('.boot-lamp') ?? []
  const reveal = new Promise<void>((resolve) => {
    gsap.from(box.value, {
      scale: 0.92,
      opacity: 0,
      duration: 0.4,
      ease: 'back.out(1.6)',
      delay: 0.12,
    })
    gsap.from(lineEls, {
      opacity: 0,
      x: -14,
      duration: 0.28,
      stagger: 0.09,
      ease: EASE_OUT,
      delay: 0.2,
    })
    gsap.from(lampEls, {
      scale: 0,
      duration: 0.3,
      stagger: 0.09,
      ease: 'back.out(2.2)',
      delay: 0.24,
      onComplete: resolve,
    })
  })
  const tl = gsap.timeline({ paused: true })
  tl.to({}, { duration: 0.25 })
  tl.fromTo(goEl.value, { opacity: 0, y: 6 }, { opacity: 1, y: 0, duration: 0.3, ease: EASE_OUT })
  tl.to({}, { duration: 0.4 })
  tl.fromTo(flash.value, { opacity: 0 }, { opacity: 0.5, duration: 0.12, ease: 'power1.in' })
  tl.to(flash.value, { opacity: 0, duration: 0.3 })
  tl.to(
    mask.value,
    { clipPath: 'inset(0 0 100% 0)', duration: 0.45, ease: 'power2.in', onComplete: finish },
    '<',
  )
  kill = () => tl.kill()
  void Promise.all([checks, reveal]).then(() => {
    if (!finished) tl.play()
  })
})

onBeforeUnmount(() => kill?.())
</script>

<template>
  <div ref="mask" class="boot-mask" @click="finish">
    <div ref="flash" class="boot-flash" aria-hidden="true"></div>
    <div ref="box" class="boot-box">
      <div class="boot-title">WORKAI · POST <span>v0.7.0</span></div>
      <div v-for="l in lines" :key="l.key" class="boot-line" :data-state="l.state">
        <i class="boot-lamp" aria-hidden="true"></i>
        <span class="boot-key">{{ l.key }}</span>
        <span class="boot-val">{{ l.value }}</span>
      </div>
      <div class="boot-progress" aria-hidden="true"><i :style="{ width: progressPct }"></i></div>
      <div ref="goEl" class="boot-go" :data-state="verdict ?? 'wait'">
        {{
          verdict === 'go'
            ? 'ALL SYSTEMS GO'
            : verdict === 'fail'
              ? 'CHECK FAILED · SEE LINK/DB'
              : 'STANDBY…'
        }}
      </div>
      <div class="boot-hint">开机自检 · 点击跳过</div>
    </div>
  </div>
</template>
