<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import type { AlertHistoryEntry } from '@/stores/alerts'
import { playSound } from '@/utils/sound'

/**
 * 告警历史回放（ALERT·LOG）：最近 50 条 raised/cleared 记录。
 * 十二轮：顶部类型统计芯片兼筛选器（ALL / NET / LINK / FAIL / CONF / BLK，固定类型序不随新告警重排），
 * 点击过滤列表后逐条回放（alert 音 + 顶部预览灯条 2.2s）；Esc / 点遮罩关闭。
 */
const props = defineProps<{ entries: AlertHistoryEntry[] }>()
const emit = defineEmits<{ close: []; clear: [] }>()

const preview = ref<AlertHistoryEntry | null>(null)
/** 'all' 或告警类型 key（net/link/fail/conf/blk） */
const filter = ref('all')
let timer: number | undefined

/** 类型 key → HUD 短标签（未知类型回落大写 key，未来新增告警源无需改面板） */
const KIND_LABEL: Record<string, string> = {
  net: 'NET',
  link: 'LINK',
  fail: 'FAIL',
  conf: 'CONF',
  blk: 'BLK',
}

function kindLabel(key: string): string {
  return KIND_LABEL[key] ?? key.toUpperCase()
}

function clock(ts: number): string {
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

/** 按类型聚合：条数 + raised/cleared 分桶（芯片文案 = 标签·总数，title 看分桶） */
const stats = computed(() => {
  const map = new Map<string, { total: number; raised: number; cleared: number }>()
  for (const e of props.entries) {
    const s = map.get(e.key) ?? { total: 0, raised: 0, cleared: 0 }
    s.total += 1
    s[e.change] += 1
    map.set(e.key, s)
  }
  // 固定顺序（KIND_LABEL 声明序，未知 key 殿后按字母序）——面板打开期间新告警到达不重排芯片
  const order = Object.keys(KIND_LABEL)
  const rank = (key: string) => {
    const i = order.indexOf(key)
    return i < 0 ? order.length : i
  }
  return [...map.entries()]
    .map(([key, s]) => ({ key, label: kindLabel(key), ...s }))
    .sort((a, b) => rank(a.key) - rank(b.key) || a.key.localeCompare(b.key))
})

const tally = computed(() => ({
  total: props.entries.length,
  raised: props.entries.filter((e) => e.change === 'raised').length,
  cleared: props.entries.filter((e) => e.change === 'cleared').length,
}))

const filtered = computed(() =>
  filter.value === 'all' ? props.entries : props.entries.filter((e) => e.key === filter.value),
)

function replay(e: AlertHistoryEntry) {
  preview.value = e
  playSound('alert')
  window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    preview.value = null
  }, 2200)
}

function onClear() {
  filter.value = 'all'
  preview.value = null
  emit('clear')
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') emit('close')
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="alertlog-mask" @click.self="emit('close')">
    <div class="alertlog-box" role="dialog" aria-label="告警历史回放">
      <header class="alertlog-head">
        <span class="alertlog-title">ALERT·LOG</span>
        <span class="alertlog-sub">MASTER·CAUTION 告警历史 · ESC 关闭</span>
      </header>

      <div v-if="entries.length" class="alertlog-stats" role="group" aria-label="按类型筛选">
        <span class="alertlog-tally">
          RAISED·{{ tally.raised }}&nbsp;&nbsp;CLEARED·{{ tally.cleared }}
        </span>
        <button
          type="button"
          class="alertlog-stat"
          :class="{ 'is-active': filter === 'all' }"
          :aria-pressed="filter === 'all'"
          @click="filter = 'all'"
        >
          ALL·{{ tally.total }}
        </button>
        <button
          v-for="s in stats"
          :key="s.key"
          type="button"
          class="alertlog-stat"
          :class="{ 'is-active': filter === s.key }"
          :aria-pressed="filter === s.key"
          :title="`${s.label}：出现 ${s.raised} / 解除 ${s.cleared}`"
          :aria-label="`${s.label}：出现 ${s.raised} / 解除 ${s.cleared}`"
          @click="filter = s.key"
        >
          {{ s.label }}·{{ s.total }}
        </button>
      </div>

      <div v-if="preview" class="alertlog-preview" role="status">
        <span class="alertlog-preview-lamp hud-beacon"></span>
        <span class="alertlog-preview-label">REPLAY · {{ preview.label }}</span>
        <span class="alertlog-preview-change" :data-change="preview.change">
          {{ preview.change === 'raised' ? 'RAISED' : 'CLEARED' }}
        </span>
      </div>

      <div v-if="filtered.length" class="alertlog-list">
        <div v-for="e in filtered" :key="e.id" class="alertlog-row">
          <span class="alertlog-time">{{ clock(e.ts) }}</span>
          <span class="alertlog-label">{{ e.label }}</span>
          <span class="alertlog-change" :data-change="e.change">
            {{ e.change === 'raised' ? 'RAISED' : 'CLEARED' }}
          </span>
          <button
            type="button"
            class="alertlog-replay"
            title="回放该告警（声音 + 预览）"
            @click="replay(e)"
          >
            ▶ 回放
          </button>
        </div>
      </div>
      <div v-else class="alertlog-empty">
        {{
          entries.length
            ? '该类型暂无记录 · 点击 ALL 查看全部'
            : '暂无告警历史 · 断链 / 失败 / 冲突事件会记录在这里'
        }}
      </div>

      <footer class="alertlog-foot">
        <button type="button" class="alertlog-clear" @click="onClear">清空历史</button>
        <span>仅保存最近 50 条 · 本机持久化</span>
      </footer>
    </div>
  </div>
</template>