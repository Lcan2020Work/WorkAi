<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import { useLogs } from '@/composables/useLogs'
import { useOverviewStore } from '@/stores/overview'
import { useTaskStore } from '@/stores/task'
import { useToastStore } from '@/stores/toast'
import { fireConfetti } from '@/utils/fx'
import { getFxTier, gsap } from '@/utils/motion'

const PRESETS = [25, 15, 5]

// 读写同源整体保留 legacy（D-8）：candidates 的 id 与 addFocus 的写入口同一空间，
// 不能换成 tasks 适配产物（log_entries.id ≠ tasks.id，会静默写错行）。
const { todayLogs, addFocus, refresh } = useLogs()
const taskStore = useTaskStore()
const ov = useOverviewStore()
const toast = useToastStore()

const presetMin = ref(25)
const remaining = ref(25 * 60)
const running = ref(false)
const targetId = ref<number | null>(null)
let handle = 0

const candidates = computed(() => todayLogs.value.filter((l) => l.type !== 'done'))

watch(
  candidates,
  (list) => {
    if (targetId.value == null && list.length) targetId.value = list[0].id
  },
  { immediate: true },
)

const R = 52
const C = 2 * Math.PI * R
const progress = computed(() => remaining.value / (presetMin.value * 60))
const clock = computed(() => {
  const m = Math.floor(remaining.value / 60)
  const s = remaining.value % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
})

/* 计时环：GSAP 驱动 stroke-dasharray 平滑过渡；开始/完成时脉冲辉光 */
const barEl = ref<SVGCircleElement | null>(null)
const ringWrap = ref<HTMLElement | null>(null)

watch(progress, (p) => {
  const bar = barEl.value
  if (!bar) return
  const target = `${p * C} ${C}`
  if (getFxTier() === 'off') {
    bar.setAttribute('stroke-dasharray', target)
    return
  }
  gsap.to(bar, {
    attr: { 'stroke-dasharray': target },
    duration: 0.6,
    ease: 'power2.out',
    overwrite: true,
  })
})

function pulseRing() {
  if (getFxTier() === 'off' || !ringWrap.value) return
  gsap.fromTo(
    ringWrap.value,
    { scale: 1 },
    {
      scale: 1.06,
      duration: 0.18,
      yoyo: true,
      repeat: 1,
      ease: 'power2.out',
      clearProps: 'transform',
    },
  )
}

onMounted(() => {
  barEl.value?.setAttribute('stroke-dasharray', `${progress.value * C} ${C}`)
  // B3 起 Dashboard 不再代刷 log store，候选列表自行取数（§四.9）
  void refresh()
})

function pickPreset(min: number) {
  presetMin.value = min
  stop(false)
  remaining.value = min * 60
}

function toggle() {
  if (running.value) {
    stop(false)
    return
  }
  running.value = true
  pulseRing()
  handle = window.setInterval(() => {
    remaining.value--
    if (remaining.value <= 0) {
      stop(true)
    }
  }, 1000)
}

function stop(finished: boolean) {
  window.clearInterval(handle)
  const wasRunning = running.value
  running.value = false
  if (!wasRunning && !finished) return
  const elapsedMin = presetMin.value - Math.floor(remaining.value / 60)
  if (finished) {
    remaining.value = 0
    pulseRing()
    logFocus(presetMin.value)
    fireConfetti()
    toast.push(`专注完成！已记录 ${presetMin.value} 分钟`)
  } else if (elapsedMin >= 1) {
    logFocus(elapsedMin)
    toast.push(`已记录 ${elapsedMin} 分钟专注时长`, 'info')
  }
  remaining.value = presetMin.value * 60
}

async function logFocus(minutes: number) {
  if (targetId.value == null) return
  try {
    await addFocus(targetId.value, minutes)
    // 双写桥已同步 tasks.spent_min：读侧补刷 tasks feed + 快照，写路径仍 legacy（§四.9）
    void taskStore.refreshToday(ov.snapDate ?? undefined)
    void ov.refresh()
  } catch (err) {
    toast.pushError(err, '专注时长写入失败')
  }
}

onBeforeUnmount(() => window.clearInterval(handle))
</script>

<template>
  <GlassCard :level="2" class="p-5">
    <div class="mb-4 flex items-center justify-between">
      <h3 class="m-0 text-base font-semibold">专注番茄钟</h3>
      <div class="segmented">
        <button
          v-for="p in PRESETS"
          :key="p"
          type="button"
          :class="{ active: presetMin === p }"
          @click="pickPreset(p)"
        >
          {{ p }}m
        </button>
      </div>
    </div>

    <div class="flex items-center gap-5">
      <div ref="ringWrap" class="timer-ring-wrap">
        <svg viewBox="0 0 120 120" class="timer-svg" aria-hidden="true">
          <circle cx="60" cy="60" :r="R" class="timer-track" />
          <circle
            ref="barEl"
            cx="60"
            cy="60"
            :r="R"
            class="timer-bar"
            transform="rotate(-90 60 60)"
          />
        </svg>
        <div class="timer-time">{{ clock }}</div>
      </div>

      <div class="flex min-w-0 flex-1 flex-col gap-3">
        <div>
          <label class="field-label" for="focus-target">专注计入</label>
          <select id="focus-target" v-model.number="targetId" class="field-input">
            <option :value="null">仅计时（不写入记录）</option>
            <option v-for="l in candidates" :key="l.id" :value="l.id">{{ l.title }}</option>
          </select>
        </div>
        <div class="flex gap-2">
          <button class="btn-glow btn-sm timer-main" type="button" @click="toggle">
            {{ running ? '暂停' : '开始专注' }}
          </button>
          <button
            v-if="running"
            class="btn-glow btn-ghost btn-sm"
            type="button"
            @click="stop(false)"
          >
            记入并结束
          </button>
        </div>
        <p class="m-0 text-xs timer-hint">完成后自动把时长写入所选记录，并触发礼花庆祝。</p>
      </div>
    </div>
  </GlassCard>
</template>
