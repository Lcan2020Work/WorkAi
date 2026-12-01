<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useLogs } from '@/composables/useLogs'
import { useTheme } from '@/composables/useTheme'
import { useToastStore } from '@/stores/toast'
import { openReport, openSyncPanel, PALETTE_OPEN_EVENT } from '@/utils/fx'

interface Command {
  id: string
  label: string
  hint: string
  icon: string
  run: () => void
}

const router = useRouter()
const { theme, setTheme } = useTheme()
const { refresh, runTemplates } = useLogs()
const toast = useToastStore()

const open = ref(false)
const query = ref('')
const active = ref(0)
const inputEl = ref<HTMLInputElement | null>(null)

const commands = computed<Command[]>(() => [
  { id: 'nav-home', label: '前往：工作总览', hint: '导航', icon: '▦', run: () => go('/overview') },
  { id: 'nav-tasks', label: '前往：今日任务', hint: '导航', icon: '☑', run: () => go('/tasks/today') },
  { id: 'nav-ai', label: '前往：AI 工作助手', hint: '导航', icon: '✦', run: () => go('/assistant') },
  {
    id: 'nav-automation',
    label: '前往：自动化规则',
    hint: '导航',
    icon: '⚡',
    run: () => go('/automation'),
  },
  { id: 'nav-settings', label: '前往：设置中心', hint: '导航', icon: '⚙', run: () => go('/settings') },
  { id: 'sync', label: '打开：同步状态与离线队列', hint: '数据', icon: '⟲', run: () => openSyncPanel() },
  {
    id: 'theme',
    label: `切换为${theme.value === 'dark' ? '亮色' : '暗色'}主题`,
    hint: '外观',
    icon: '◐',
    run: () => setTheme(theme.value === 'dark' ? 'light' : 'dark'),
  },
  { id: 'report-day', label: '生成今日工作报告', hint: 'AI', icon: '✍', run: () => openReport('day') },
  { id: 'report-week', label: '生成本周工作报告', hint: 'AI', icon: '✍', run: () => openReport('week') },
  {
    id: 'refresh',
    label: '刷新今日数据',
    hint: '数据',
    icon: '⟳',
    run: () => {
      void refresh()
      toast.push('已刷新', 'info')
    },
  },
  {
    id: 'tpl-run',
    label: '立即生成今日重复任务',
    hint: '模板',
    icon: '↻',
    run: () => {
      void runTemplates().then((n) => toast.push(n ? `已生成 ${n} 条重复任务` : '今日重复任务已存在', 'info'))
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
</template>
