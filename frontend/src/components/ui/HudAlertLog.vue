<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { AlertHistoryEntry } from '@/stores/alerts'
import { playSound } from '@/utils/sound'

/**
 * 告警历史回放（ALERT·LOG）：最近 50 条 raised/cleared 记录。
 * 十二轮：顶部类型统计芯片兼筛选器（ALL / NET / LINK / FAIL / CONF / BLK，固定类型序不随新告警重排），
 * 点击过滤列表后逐条回放（alert 音 + 顶部预览灯条 2.2s）；Esc / 点遮罩关闭。
 * 十三轮：面板内全键盘操控——←/→ 环绕切换芯片并即时筛选，↑/↓ 在筛选结果中移动行光标，
 * Enter 回放选中行（行回放 / 清空按钮保留原生 Enter）。
 * 十三轮审查 P2 落实：行光标改按记录 id 定位（新告警插入不漂移、被 50 条截断挤出时退回首行）；
 * filter 为芯片唯一事实源（stats 类型消失时自动复位 ALL）；行补 aria-current、对话框补 aria-modal。
 * 十三轮审查二次：Tab / Shift+Tab 在面板内环绕——兑现 aria-modal 的焦点陷阱语义；
 * 列表补 role=list/listitem，使 aria-current 可被读屏播报。
 * 三次审查补充：上层模态（.modal-mask）叠开时让位或把焦点补进上层首个可聚焦元素；本层无聚焦元素时焦点锚回对话框本体。
 */
const props = defineProps<{ entries: AlertHistoryEntry[] }>()
const emit = defineEmits<{ close: []; clear: [] }>()

const preview = ref<AlertHistoryEntry | null>(null)
/** 'all' 或告警类型 key（net/link/fail/conf/blk）——芯片筛选的唯一事实源 */
const filter = ref('all')
/** 行光标按记录 id 定位：面板打开期间新告警头部插入不会让高亮漂移到其他记录 */
const cursorId = ref<string | null>(null)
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

/** 行光标当前定位的记录 id（未手动移动时默认首行；被 50 条截断挤出筛选结果时退回首行） */
const cursorRowId = computed(() => {
  const list = filtered.value
  if (!list.length) return null
  return list.some((e) => e.id === cursorId.value) ? cursorId.value : list[0].id
})

/** 当前筛选类型被 50 条窗口挤出（stats 中消失）时复位到 ALL，避免无 active 芯片与环绕错乱 */
watch(stats, (list) => {
  if (filter.value !== 'all' && !list.some((s) => s.key === filter.value)) {
    filter.value = 'all'
    cursorId.value = null
  }
})

/** 选中芯片（0 = ALL，i+1 = 第 i 个类型芯片）：filter 为单一事实源，行光标复位 */
function selectChip(idx: number) {
  const s = idx > 0 ? stats.value[idx - 1] : undefined
  filter.value = s?.key ?? 'all'
  cursorId.value = null
}

/** ←/→ 环绕移动芯片光标（基准由 filter 反查，范围 = ALL + 当前存在的类型芯片，固定序） */
function stepChip(dir: 1 | -1) {
  const base = filter.value === 'all' ? 0 : stats.value.findIndex((s) => s.key === filter.value) + 1
  const n = stats.value.length + 1
  selectChip((((base + dir) % n) + n) % n)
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
function onRowReplay(e: AlertHistoryEntry) {
  cursorId.value = e.id
  replay(e)
}

function onClear() {
  filter.value = 'all'
  cursorId.value = null
  preview.value = null
  emit('clear')
}

/** 输入态守卫：叠加的命令面板等输入框内的按键直接放行，避免双触发 */
function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  if (!el) return false
  return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName ?? '') || el.isContentEditable
}

/** 面板内可聚焦元素（对话框本体 tabindex=-1 不计入）：Tab 环绕的边界来源 */
function focusables(): HTMLElement[] {
  const box = boxEl.value
  if (!box) return []
  return [
    ...box.querySelectorAll<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
    ),
  ].filter((el) => !el.hasAttribute('disabled') && el.offsetParent !== null)
}

function onKey(e: KeyboardEvent) {
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (isTyping(e.target)) return
  if (e.key === 'Escape') {
    emit('close')
    return
  }
  // 焦点陷阱：Tab / Shift+Tab 在面板内环绕，不落到遮罩背后的背景控件（与 aria-modal 声明一致）
  if (e.key === 'Tab') {
    // 上层模态（命令面板/报告/同步面板）叠开：任一层包含焦点即让位交给上层；
    // 焦点不在上层时补进最上层（DOM 末位，同 z-index 后者在上）首个可聚焦元素——
    // 绝不拉回被遮挡的本层；上层无可聚焦元素时交还原生顺序焦点
    const uppers = [...document.querySelectorAll<HTMLElement>('.modal-mask')]
    if (uppers.length) {
      if (uppers.some((m) => m.contains(document.activeElement))) return
      const first = uppers[uppers.length - 1].querySelector<HTMLElement>(
        'input, button, [href], select, textarea, [tabindex]:not([tabindex="-1"])',
      )
      if (!first) return
      first.focus()
      e.preventDefault()
      return
    }
    const list = focusables()
    if (!list.length) {
      // 不变量：页脚清空按钮恒渲染，focusables 恒非空，此分支仅为兜底；
      // 若被激活则焦点锚回对话框本体并照旧拦截 Tab（无更优去处，与 aria-modal 语义一致）
      boxEl.value?.focus({ preventScroll: true })
      e.preventDefault()
      return
    }
    const active = document.activeElement as HTMLElement | null
    const idx = active ? list.indexOf(active) : -1
    if (idx < 0) {
      // 焦点在面板外（或停在对话框本体）：拉回面板内，按方向落到首/末元素
      const fallback = e.shiftKey ? list[list.length - 1] : list[0]
      fallback.focus()
      e.preventDefault()
      return
    }
    if (!e.shiftKey && idx === list.length - 1) {
      list[0].focus()
      e.preventDefault()
    } else if (e.shiftKey && idx === 0) {
      list[list.length - 1].focus()
      e.preventDefault()
    }
    return
  }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    if (props.entries.length) stepChip(e.key === 'ArrowRight' ? 1 : -1)
    e.preventDefault()
    return
  }
  if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    const list = filtered.value
    if (!list.length) return
    const cur = list.findIndex((x) => x.id === cursorRowId.value)
    const d = e.key === 'ArrowDown' ? 1 : -1
    const next = Math.min(list.length - 1, Math.max(0, (cur < 0 ? 0 : cur) + d))
    cursorId.value = list[next].id
    e.preventDefault()
    // 光标移出视口时跟随滚动（列表可滚动，长列表下键盘选择不丢视线）
    void nextTick(() => {
      document.querySelectorAll('.alertlog-row')[next]?.scrollIntoView({ block: 'nearest' })
    })
    return
  }
  if (e.key === 'Enter') {
    const t = e.target as HTMLElement | null
    // 交互元素（芯片/回放/清空等按钮）保留原生 Enter 语义，避免吞掉筛选切换
    if (t?.closest('button, a, [role="button"]')) return
    const target = filtered.value.find((x) => x.id === cursorRowId.value)
    if (target) {
      onRowReplay(target)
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
    <div
      ref="boxEl"
      class="alertlog-box"
      role="dialog"
      aria-modal="true"
      aria-label="告警历史回放"
      tabindex="-1"
    >
      <header class="alertlog-head">
        <span class="alertlog-title">ALERT·LOG</span>
        <span class="alertlog-sub"
          >MASTER·CAUTION 告警历史 · ←/→ 筛选 · ↑/↓ 选择 · Enter 回放 · ESC 关闭</span
        >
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

      <div v-if="filtered.length" class="alertlog-list" role="list" aria-label="告警记录">
        <div
          v-for="e in filtered"
          :key="e.id"
          class="alertlog-row"
          role="listitem"
          :class="{ 'is-cursor': e.id === cursorRowId }"
          :aria-current="e.id === cursorRowId ? 'true' : undefined"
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
            @click="onRowReplay(e)"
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
