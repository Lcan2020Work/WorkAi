<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import { useLogs } from '@/composables/useLogs'
import { useToastStore } from '@/stores/toast'
import { fireConfetti } from '@/utils/fx'

const PRESETS = [25, 15, 5]

const { todayLogs, addFocus } = useLogs()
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
      <div class="timer-ring-wrap">
        <svg viewBox="0 0 120 120" class="timer-svg" aria-hidden="true">
          <circle cx="60" cy="60" :r="R" class="timer-track" />
          <circle
            cx="60"
            cy="60"
            :r="R"
            class="timer-bar"
            :stroke-dasharray="`${progress * C} ${C}`"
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
