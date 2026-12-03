<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import type { AlertHistoryEntry } from '@/stores/alerts'
import { playSound } from '@/utils/sound'

/**
 * 告警历史回放（ALERT·LOG）：最近 50 条 raised/cleared 记录。
 * 十二轮：顶部类型统计芯片兼筛选器（ALL / NET / LINK / FAIL / CONF / BLK，固定类型序不随新告警重排），
 * 点击过滤列表后逐条回放（alert 音 + 顶部预览灯条 2.2s）；Esc / 点遮罩关闭。
 * 十三轮：面板内全键盘操控——←/→ 环绕切换芯片并即时筛选，↑/↓ 在筛选结果中移动行光标，
 * Enter 回放选中行（行回放 / 清空按钮保留原生 Enter）。
 */
const props = defineProps<{ entries: AlertHistoryEntry[] }>()
const emit = defineEmits<{ close: []; clear: [] }>()

const preview = ref<AlertHistoryEntry | null>(null)
/** 'all' 或告警类型 key（net/link/fail/conf/blk） */
const filter = ref('all')
/** 键盘光标：chipCursor 0 = ALL、1..n = 固定序类型芯片；rowCursor 为筛选结果内的行下标 */
const chipCursor = ref(0)
const rowCursor = ref(0)
/** 对话框根节点：打开时移入焦点，使 Enter 直接走回放分支（而非触发按钮的原生 click） */
const boxEl = ref<HTMLElement | null>(null)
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

/** 选中芯片（0 = ALL，i+1 = 第 i 个类型芯片）：同步筛选与光标，重置行光标 */
function selectChip(idx: number) {
  const s = idx > 0 ? stats.value[idx - 1] : undefined
  chipCursor.value = s ? idx : 0
  filter.value = s?.key ?? 'all'
  rowCursor.value = 0
}

/** ←/→ 环绕移动芯片光标（范围 = ALL + 当前存在的类型芯片，固定序） */
function stepChip(dir: 1 | -1) {
  const n = stats.value.length + 1
  selectChip((((chipCursor.value + dir) % n) + n) % n)
}

function replay(e: AlertHistoryEntry) {
  preview.value = e
  playSound('alert')
  window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    preview.value = null
  }, 2200)
}

/** 行内回放（鼠标 ▶ 或 Enter）：同步行光标后回放 */
function onRowReplay(e: AlertHistoryEntry, i: number) {
  rowCursor.value = i
  replay(e)
}

function onClear() {
  filter.value = 'all'
  chipCursor.value = 0
  rowCursor.value = 0
  preview.value = null
  emit('clear')
}

/** 输入态守卫：叠加的命令面板等输入框内的按键直接放行，避免双触发 */
function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  if (!el) return false
  return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName ?? '') || el.isContentEditable
}

function onKey(e: KeyboardEvent) {
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (isTyping(e.target)) return
  if (e.key === 'Escape') {
    emit('close')
    return
  }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    if (props.entries.length) stepChip(e.key === 'ArrowRight' ? 1 : -1)
    e.preventDefault()
    return
  }
  if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    const len = filtered.value.length
    if (!len) return
    const d = e.key === 'ArrowDown' ? 1 : -1
    rowCursor.value = Math.min(len - 1, Math.max(0, rowCursor.value + d))
    e.preventDefault()
    // 光标移出视口时跟随滚动（列表可滚动，长列表下键盘选择不丢视线）
    void nextTick(() => {
      document.querySelectorAll('.alertlog-row')[rowCursor.value]?.scrollIntoView({ block: 'nearest' })
    })
    return
  }
  if (e.key === 'Enter') {
    const t = e.target as HTMLElement | null
    // 交互元素（芯片/回放/清空等按钮）保留原生 Enter 语义，避免吞掉筛选切换
    if (t?.closest('button, a, [role="button"]')) return
    if (filtered.value.length) {
      const i = Math.min(rowCursor.value, filtered.value.length - 1)
      onRowReplay(filtered.value[i], i)
      e.preventDefault()
    }
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKey)
  // 焦点移入对话框：打开即 Enter 直接回放，不依赖触发按钮的焦点位置
  boxEl.value?.focus({ preventScroll: true })
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="alertlog-mask" @click.self="emit('close')">
    <div ref="boxEl" class="alertlog-box" role="dialog" aria-label="告警历史回放" tabindex="-1">
      <header class="alertlog-head">
        <span class="alertlog-title">ALERT·LOG</span>
        <span class="alertlog-sub">MASTER·CAUTION 告警历史 · ←/→ 筛选 · ↑/↓ 选择 · Enter 回放 · ESC 关闭</span>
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
          @click="selectChip(0)"
        >
          ALL·{{ tally.total }}
        </button>
        <button
          v-for="(s, i) in stats"
          :key="s.key"
          type="button"
          class="alertlog-stat"
          :class="{ 'is-active': filter === s.key }"
          :aria-pressed="filter === s.key"
          :title="`${s.label}：出现 ${s.raised} / 解除 ${s.cleared}`"
          :aria-label="`${s.label}：出现 ${s.raised} / 解除 ${s.cleared}`"
          @click="selectChip(i + 1)"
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
        <div
          v-for="(e, i) in filtered"
          :key="e.id"
          class="alertlog-row"
          :class="{ 'is-cursor': rowCursor === i }"
        >
          <span class="alertlog-time">{{ clock(e.ts) }}</span>
          <span class="alertlog-label">{{ e.label }}</span>
          <span class="alertlog-change" :data-change="e.change">
            {{ e.change === 'raised' ? 'RAISED' : 'CLEARED' }}
          </span>
          <button
            type="button"
            class="alertlog-replay"
            title="回放该告警（声音 + 预览）"
            @click="onRowReplay(e, i)"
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