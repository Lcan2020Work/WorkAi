<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { runTemplates } from '@/api/logs'
import { search } from '@/api/search'
import { useTheme } from '@/composables/useTheme'
import { NAV_SECTIONS, type NavItem } from '@/config/nav'
import { useOverviewStore } from '@/stores/overview'
import { useTaskStore } from '@/stores/task'
import { useToastStore } from '@/stores/toast'
import { SEARCH_ENTITIES, SEARCH_ENTITY_LABELS, type SearchHit } from '@/types/search'
import { openReport, openSyncPanel, PALETTE_OPEN_EVENT } from '@/utils/fx'
import { modalEnter, modalLeave } from '@/utils/motion'

interface Command {
  id: string
  label: string
  hint: string
  icon: string
  run: () => void
}

const router = useRouter()
const { theme, setTheme } = useTheme()
const taskStore = useTaskStore()
const ov = useOverviewStore()
const toast = useToastStore()

const open = ref(false)
const query = ref('')
const active = ref(0)
const inputEl = ref<HTMLInputElement | null>(null)

/** 面板图标用字形，nav.ts 里的 icon 是 SVG path，两者不能共用。 */
const NAV_GLYPHS: Record<string, string> = {
  '/overview': '▦',
  '/tasks/today': '☑',
  '/projects': '▤',
  '/schedule': '▧',
  '/outcomes': '★',
  '/inbox': '✎',
  '/materials': '▣',
  '/files': '▱',
  '/search': '◎',
  '/reviews/daily': '☑',
  '/reports': '✍',
  '/kb': '▥',
  '/experience': '◆',
  '/assistant': '✦',
  '/automation': '⚡',
  '/system/data': '⛁',
  '/settings': '⚙',
  '/me': '◉',
  '/me/sync': '⟲',
  '/logout': '⏏',
}

/**
 * 导航项由 config/nav.ts 单源生成（ADR-015 第 1 条）。
 * 之前这里手写了一份五个条的菜单，与侧栏双写——新增板块时面板注定漂移。
 * 未落地的模块也进面板（带里程碑），点了进占位页：方向可见、不假装已能做。
 */
function navCommands(): Command[] {
  return NAV_SECTIONS.flatMap((section) =>
    section.items.map((item) => ({
      id: `nav${item.to.replace(/[^a-z0-9]/gi, '-')}`,
      label: `前往：${item.label}${item.ready || !item.milestone ? '' : `（${item.milestone}）`}`,
      hint: section.label,
      icon: NAV_GLYPHS[item.to] ?? '▸',
      run: () => runNav(item),
    })),
  )
}

function runNav(item: NavItem) {
  switch (item.action) {
    case 'report':
      openReport('day')
      return
    case 'sync':
      openSyncPanel()
      return
    case 'logout':
      go('/logout')
      return
    case 'palette':
      // M2-D 起 /search 有真页面；旧入口（action）统一跳到搜索页
      go('/search')
      return
    default:
      go(item.to)
  }
}

const commands = computed<Command[]>(() => [
  ...navCommands(),
  {
    id: 'theme',
    label: `切换为${theme.value === 'dark' ? '亮色' : '暗色'}主题`,
    hint: '外观',
    icon: '◐',
    run: () => setTheme(theme.value === 'dark' ? 'light' : 'dark'),
  },
  {
    id: 'report-day',
    label: '生成今日工作报告',
    hint: 'AI',
    icon: '✍',
    run: () => openReport('day'),
  },
  {
    id: 'report-week',
    label: '生成本周工作报告',
    hint: 'AI',
    icon: '✍',
    run: () => openReport('week'),
  },
  {
    id: 'refresh',
    label: '刷新今日数据',
    hint: '数据',
    icon: '⟳',
    run: () => {
      // B5：log store 退役，双刷改 tasks feed + /overview 快照（同源，§四.11）
      void taskStore.refreshToday(ov.snapDate ?? undefined)
      void ov.refresh()
      toast.push('已刷新', 'info')
    },
  },
  {
    id: 'tpl-run',
    label: '立即生成今日重复任务',
    hint: '模板',
    icon: '↻',
    run: () => {
      void runTemplates().then((r) => {
        // 模板物化仍走 legacy 双写桥（D-10），成功后补刷 tasks feed + 快照
        void taskStore.refreshToday(ov.snapDate ?? undefined)
        void ov.refresh()
        toast.push(r.created ? `已生成 ${r.created} 条重复任务` : '今日重复任务已存在', 'info')
      })
    },
  },
])

const filtered = computed(() => {
  const q = query.value.trim()
  if (!q) return commands.value
  return commands.value.filter((c) => c.label.includes(q) || c.hint.includes(q))
})

/* ── 跨实体搜索（M2-D，信息管理 §六.2）：输入 ≥2 字并行查 /search，
     结果以独立分组插在动作下方；命令与命中共享一套键盘导航。 ── */
const HIT_ROUTES: Record<string, string> = {
  task: '/tasks/today',
  capture: '/inbox',
  material: '/materials',
  file: '/files',
}

const hits = ref<SearchHit[]>([])
/** 命中对应的关键词（与当前输入不同时说明是旧结果，不渲染）。 */
const hitQuery = ref('')
let searchTimer: ReturnType<typeof setTimeout> | undefined
let searchSeq = 0

watch(query, (value) => {
  clearTimeout(searchTimer)
  const kw = value.trim()
  if (kw.length < 2) {
    hits.value = []
    hitQuery.value = ''
    return
  }
  searchTimer = setTimeout(() => void runSearch(kw), 300)
})

async function runSearch(kw: string) {
  const seq = ++searchSeq
  try {
    const data = await search(kw)
    // 乱序响应丢弃：只采纳最后一次查询的结果，避免旧词覆盖新词
    if (seq !== searchSeq || !data) return
    const flat: SearchHit[] = []
    for (const entity of SEARCH_ENTITIES) flat.push(...(data.groups[entity]?.items ?? []))
    hits.value = flat.slice(0, 12)
    hitQuery.value = kw
  } catch {
    // 面板搜索是增强而非依赖：失败静默，命令列表照常可用
    hits.value = []
  }
}

/** 键盘导航行集：命令在前、命中在后，active 索引跨两者。 */
type Row = { kind: 'cmd'; cmd: Command } | { kind: 'hit'; hit: SearchHit }

const rows = computed<Row[]>(() => [
  ...filtered.value.map((cmd): Row => ({ kind: 'cmd', cmd })),
  ...hits.value.map((hit): Row => ({ kind: 'hit', hit })),
])

function runHit(hit: SearchHit) {
  go(HIT_ROUTES[hit.entity] ?? '/search')
}

function go(path: string) {
  void router.push(path)
  close()
}

function close() {
  open.value = false
  query.value = ''
  active.value = 0
  hits.value = []
  hitQuery.value = ''
  clearTimeout(searchTimer)
}

function show() {
  open.value = true
  query.value = ''
  active.value = 0
  void nextTick(() => inputEl.value?.focus())
}

function runCommand(cmd: Command) {
  close()
  cmd.run()
}

function runRow(row: Row | undefined) {
  if (!row) return
  if (row.kind === 'cmd') {
    close()
    row.cmd.run()
  } else {
    runHit(row.hit)
  }
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    if (open.value) close()
    else show()
    return
  }
  if (e.key === 'Escape' && open.value) close()
}

function onPaletteOpen() {
  show()
}

function onInputKeydown(e: KeyboardEvent) {
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    active.value = Math.min(rows.value.length - 1, active.value + 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    active.value = Math.max(0, active.value - 1)
  } else if (e.key === 'Enter') {
    e.preventDefault()
    runRow(rows.value[active.value])
  }
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown)
  window.addEventListener(PALETTE_OPEN_EVENT, onPaletteOpen)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  window.removeEventListener(PALETTE_OPEN_EVENT, onPaletteOpen)
  clearTimeout(searchTimer)
})
</script>

<template>
  <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
    <div v-if="open" class="modal-mask palette-mask" @click.self="close">
      <div class="palette glass-3" role="dialog" aria-label="命令面板">
        <input
          ref="inputEl"
          v-model="query"
          class="palette-input"
          placeholder="输入命令或目的地…"
          @keydown="onInputKeydown"
        />
        <ul class="palette-list m-0">
          <li
            v-for="(cmd, i) in filtered"
            :key="cmd.id"
            :class="['palette-item', i === active ? 'active' : '']"
            @click="runCommand(cmd)"
            @mouseenter="active = i"
          >
            <span class="palette-icon" aria-hidden="true">{{ cmd.icon }}</span>
            <span class="flex-1 truncate">{{ cmd.label }}</span>
            <span class="palette-hint">{{ cmd.hint }}</span>
          </li>
          <template v-if="hits.length && hitQuery === query.trim()">
            <li class="palette-section">搜索结果 · {{ hitQuery }}</li>
            <li
              v-for="(hit, j) in hits"
              :key="`hit-${hit.entity}-${hit.id}`"
              :class="['palette-item', filtered.length + j === active ? 'active' : '']"
              @click="runHit(hit)"
              @mouseenter="active = filtered.length + j"
            >
              <span class="palette-icon" aria-hidden="true">◎</span>
              <span class="flex-1 truncate">{{ hit.title }}</span>
              <span class="palette-hint">{{ SEARCH_ENTITY_LABELS[hit.entity] }}</span>
            </li>
          </template>
          <li v-if="!rows.length" class="palette-empty">没有匹配的命令</li>
        </ul>
        <div class="palette-foot">Ctrl + K 开关 · ↑ ↓ 选择 · Enter 执行 · Esc 关闭 · 输入 ≥2 字搜全局</div>
      </div>
    </div>
  </Transition>
</template>
