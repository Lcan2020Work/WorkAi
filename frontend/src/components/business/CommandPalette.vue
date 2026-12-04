<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { runTemplates } from '@/api/logs'
import { useTheme } from '@/composables/useTheme'
import { NAV_SECTIONS, type NavItem } from '@/config/nav'
import { useOverviewStore } from '@/stores/overview'
import { useTaskStore } from '@/stores/task'
import { useToastStore } from '@/stores/toast'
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
      // 面板本身就是当前唯一的检索入口，不能再“打开自己”
      toast.push('跳任务 / 资料 / 知识库的全文搜索 M2 接入；当前面板只索引命令与导航', 'info')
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

function go(path: string) {
  void router.push(path)
  close()
}

function close() {
  open.value = false
  query.value = ''
  active.value = 0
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
    active.value = Math.min(filtered.value.length - 1, active.value + 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    active.value = Math.max(0, active.value - 1)
  } else if (e.key === 'Enter') {
    e.preventDefault()
    const cmd = filtered.value[active.value]
    if (cmd) runCommand(cmd)
  }
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown)
  window.addEventListener(PALETTE_OPEN_EVENT, onPaletteOpen)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  window.removeEventListener(PALETTE_OPEN_EVENT, onPaletteOpen)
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
          <li v-if="!filtered.length" class="palette-empty">没有匹配的命令</li>
        </ul>
        <div class="palette-foot">Ctrl + K 开关 · ↑ ↓ 选择 · Enter 执行 · Esc 关闭</div>
      </div>
    </div>
  </Transition>
</template>
