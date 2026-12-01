<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import CommandPalette from '@/components/business/CommandPalette.vue'
import ReportModal from '@/components/business/ReportModal.vue'
import SyncPanel from '@/components/business/SyncPanel.vue'
import ConfettiHost from '@/components/ui/ConfettiHost.vue'
import ThemeToggle from '@/components/ui/ThemeToggle.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { NAV_SECTIONS, type NavItem } from '@/config/nav'
import { useOfflineStore } from '@/stores/offline'
import { prettyDate, todayStr } from '@/utils/date'
import { openPalette, openReport, openSyncPanel } from '@/utils/fx'

const route = useRoute()
const router = useRouter()
const offline = useOfflineStore()
const title = computed(() => (route.meta.title as string) ?? 'WorkAi')
const subtitle = computed(() => `${prettyDate(todayStr())} · 本地优先的智能工作流`)
const sections = NAV_SECTIONS

/** 部分导航项是动作（命令面板 / 报告 / 同步面板），不是路由。 */
function onNavClick(item: NavItem) {
  if (item.action === 'palette') return openPalette()
  if (item.action === 'report') return openReport('day')
  if (item.action === 'sync') return openSyncPanel()
  if (item.action === 'logout') return router.push('/logout')
  return undefined
}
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
        <div v-for="section in sections" :key="section.key" class="nav-group">
          <div class="nav-group-label">{{ section.label }}</div>
          <component
            :is="item.action ? 'button' : RouterLink"
            v-for="item in section.items"
            :key="item.to"
            v-bind="item.action ? { type: 'button' } : { to: item.to }"
            class="nav-link"
            @click="onNavClick(item)"
          >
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
            <span class="flex-1 truncate">{{ item.label }}</span>
            <span v-if="item.milestone" class="nav-milestone">{{ item.milestone }}</span>
          </component>
        </div>
      </nav>

      <div class="side-status">
        <div class="flex items-center gap-2">
          <span :class="['status-dot', !offline.online && 'status-dot-off']"></span>
          {{ offline.online ? '后端已连接' : '离线模式（数据仍在本机）' }}
        </div>
        <button v-if="offline.pending || offline.needsAttention" class="side-sync" type="button" @click="openSyncPanel">
          {{ offline.pending }} 条待补传<template v-if="offline.needsAttention"> · {{ offline.needsAttention }} 条待处理</template>
        </button>
        <div v-else>v0.5.0 · 变更集同步已就位（outbox 已对齐 /sync/push）</div>
      </div>
    </aside>

    <div class="main-area">
      <header class="topbar">
        <div>
          <h1 class="page-title text-gradient-flow">{{ title }}</h1>
          <p class="topbar-sub">{{ subtitle }}</p>
        </div>
        <div class="flex items-center gap-3">
          <button class="sync-pill" type="button" title="同步状态" @click="openSyncPanel">
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              aria-hidden="true"
            >
              <path d="M4 12a8 8 0 0 1 13.7-5.7L20 8M20 12a8 8 0 0 1-13.7 5.7L4 16" />
            </svg>
            同步
            <span v-if="offline.pending + offline.needsAttention" class="sync-badge">
              {{ offline.pending + offline.needsAttention }}
            </span>
          </button>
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
    <SyncPanel />
    <ConfettiHost />
  </div>
</template>
