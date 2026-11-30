<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'

import CommandPalette from '@/components/business/CommandPalette.vue'
import ReportModal from '@/components/business/ReportModal.vue'
import ConfettiHost from '@/components/ui/ConfettiHost.vue'
import ThemeToggle from '@/components/ui/ThemeToggle.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { useOfflineStore } from '@/stores/offline'
import { prettyDate, todayStr } from '@/utils/date'
import { openPalette } from '@/utils/fx'

const route = useRoute()
const offline = useOfflineStore()
const title = computed(() => (route.meta.title as string) ?? 'WorkAi')
const subtitle = computed(() => `${prettyDate(todayStr())} · 本地优先的智能工作流`)

const navItems = [
  { to: '/', label: '今日工作流', icon: 'M4 5h7v7H4zM13 5h7v4h-7zM13 13h7v6h-7zM4 16h7v3H4z' },
  { to: '/logs', label: '工作记录', icon: 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01' },
  { to: '/ai', label: 'AI 助手', icon: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3zM19 17l.8 2.2L22 20l-2.2.8L19 23l-.8-2.2L16 20l2.2-.8L19 17z' },
  { to: '/automation', label: '自动化规则', icon: 'M13 2L4.5 13.5H11L9.5 22 19 10h-6.5L13 2z' },
  { to: '/settings', label: '设置', icon: 'M21 6h-7M10 6H3M21 12h-9M8 12H3M21 18h-5M12 18H3M12 4v4M6 10v4M14 16v4' },
]
</script>

<template>
  <div class="app-shell">
    <div class="aurora-bg" aria-hidden="true">
      <span class="aurora-blob b1"></span>
      <span class="aurora-blob b2"></span>
      <span class="aurora-blob b3"></span>
      <div class="grid-overlay"></div>
      <div class="noise-overlay"></div>
    </div>

    <aside class="sidebar glass-1">
      <div class="side-brand">
        <span class="glow-orb h-9 w-9 text-sm font-bold">W</span>
        <div class="side-brand-text">
          <div class="text-[15px] font-bold leading-tight">WorkAi</div>
          <div class="text-[11px] side-caption">本地优先 · 智能工作流</div>
        </div>
      </div>

      <nav class="side-nav">
        <RouterLink v-for="item in navItems" :key="item.to" :to="item.to" class="nav-link">
          <svg
            width="17"
            height="17"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path :d="item.icon" />
          </svg>
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="side-status">
        <div class="flex items-center gap-2">
          <span :class="['status-dot', !offline.online && 'status-dot-off']"></span>
          {{ offline.online ? '数据库已连接' : '离线模式' }}
        </div>
        <div v-if="offline.pending" class="side-sync">
          {{ offline.pending }} 条待同步 · 联网后自动重放
        </div>
        <div v-else>v0.5.0 · Web + APP + 桌面精灵 + 自动化</div>
      </div>
    </aside>

    <div class="main-area">
      <header class="topbar">
        <div>
          <h1 class="page-title text-gradient-flow">{{ title }}</h1>
          <p class="topbar-sub">{{ subtitle }}</p>
        </div>
        <div class="flex items-center gap-3">
          <button class="kbd-chip" type="button" title="命令面板" @click="openPalette">
            Ctrl K
          </button>
          <ThemeToggle />
        </div>
      </header>

      <main class="content">
        <RouterView />
      </main>
    </div>

    <ToastHost />
    <CommandPalette />
    <ReportModal />
    <ConfettiHost />
  </div>
</template>
