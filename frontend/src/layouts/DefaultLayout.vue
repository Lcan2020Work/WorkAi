<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import CommandPalette from '@/components/business/CommandPalette.vue'
import ReportModal from '@/components/business/ReportModal.vue'
import SyncPanel from '@/components/business/SyncPanel.vue'
import ConfettiHost from '@/components/ui/ConfettiHost.vue'
import ParticleNebula from '@/components/ui/ParticleNebula.vue'
import ThemeToggle from '@/components/ui/ThemeToggle.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { NAV_SECTIONS, type NavItem } from '@/config/nav'
import { useOfflineStore } from '@/stores/offline'
import { prettyDate, todayStr } from '@/utils/date'
import { openPalette, openReport, openSyncPanel } from '@/utils/fx'
import { EASE_OUT, getFxTier, gsap, pageEnter, pageLeave } from '@/utils/motion'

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

/* ---------- 侧栏分组折叠：占位集中的组默认收起，状态存 localStorage ---------- */
const NAV_COLLAPSE_KEY = 'workai:nav-collapsed'
const DEFAULT_COLLAPSED = ['info', 'review', 'me', 'logout']

function loadCollapsed(): string[] {
  try {
    const raw = localStorage.getItem(NAV_COLLAPSE_KEY)
    if (raw) {
      const arr: unknown = JSON.parse(raw)
      if (Array.isArray(arr)) return arr.filter((k): k is string => typeof k === 'string')
    }
  } catch {
    // 解析失败回落默认折叠集
  }
  return [...DEFAULT_COLLAPSED]
}

const collapsed = ref<string[]>(loadCollapsed())

function isCollapsed(key: string) {
  return collapsed.value.includes(key)
}

function persistCollapsed() {
  localStorage.setItem(NAV_COLLAPSE_KEY, JSON.stringify(collapsed.value))
}

function toggleGroup(key: string) {
  collapsed.value = isCollapsed(key)
    ? collapsed.value.filter((k) => k !== key)
    : [...collapsed.value, key]
  persistCollapsed()
  void nextTick(() => positionGlider(true))
}

/* ---------- 侧边栏活动指示条：GSAP 滑动跟随当前导航项 ---------- */
const navEl = ref<HTMLElement | null>(null)
const gliderEl = ref<HTMLElement | null>(null)
let navObserver: ResizeObserver | undefined

function positionGlider(animate: boolean) {
  const nav = navEl.value
  const glider = gliderEl.value
  if (!nav || !glider) return
  const active = nav.querySelector<HTMLElement>('.nav-link.router-link-active')
  const body = active?.closest('.nav-group-body')
  if (!active || (body && !body.classList.contains('open'))) {
    gsap.to(glider, { opacity: 0, duration: 0.15 })
    return
  }
  const vars = {
    x: active.offsetLeft,
    y: active.offsetTop,
    width: active.offsetWidth,
    height: active.offsetHeight,
    opacity: 1,
  }
  if (animate && getFxTier() !== 'off') gsap.to(glider, { ...vars, duration: 0.35, ease: EASE_OUT })
  else gsap.set(glider, vars)
}

watch(
  () => route.path,
  (path) => {
    // 命令面板等入口可能跳进折叠组：自动展开所在分组
    const sec = sections.find((s) => s.items.some((i) => i.to === path))
    if (sec && isCollapsed(sec.key)) {
      collapsed.value = collapsed.value.filter((k) => k !== sec.key)
      persistCollapsed()
    }
    void nextTick(() => positionGlider(true))
  },
)

onMounted(() => {
  void nextTick(() => positionGlider(false))
  if (navEl.value) {
    navObserver = new ResizeObserver(() => positionGlider(false))
    navObserver.observe(navEl.value)
  }
})

onBeforeUnmount(() => navObserver?.disconnect())
</script>

<template>
  <div class="app-shell">
    <div class="aurora-bg" aria-hidden="true">
      <span class="aurora-blob b1"></span>
      <span class="aurora-blob b2"></span>
      <span class="aurora-blob b3"></span>
      <div class="grid-overlay"></div>
      <div class="noise-overlay"></div>
      <ParticleNebula />
    </div>

    <aside class="sidebar glass-1">
      <div class="side-brand">
        <span class="glow-orb h-9 w-9 text-sm font-bold">W</span>
        <div class="side-brand-text">
          <div class="text-[15px] font-bold leading-tight">WorkAi</div>
          <div class="text-[11px] side-caption">本地优先 · 智能工作流</div>
        </div>
      </div>

      <nav ref="navEl" class="side-nav">
        <span ref="gliderEl" class="nav-glider" aria-hidden="true"></span>
        <div v-for="section in sections" :key="section.key" class="nav-group">
          <button
            :class="['nav-group-label', { closed: isCollapsed(section.key) }]"
            type="button"
            :aria-expanded="!isCollapsed(section.key)"
            @click="toggleGroup(section.key)"
          >
            <span class="flex-1">{{ section.label }}</span>
            <span v-if="isCollapsed(section.key)" class="nav-group-count">
              {{ section.items.length }}
            </span>
            <svg
              class="nav-chevron"
              width="11"
              height="11"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.4"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path d="M6 9l6 6 6-6" />
            </svg>
          </button>
          <div :class="['nav-group-body', { open: !isCollapsed(section.key) }]">
            <div class="nav-group-inner">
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
          </div>
        </div>
      </nav>

      <div class="side-status">
        <div class="flex items-center gap-2">
          <span :class="['status-dot', !offline.online && 'status-dot-off']"></span>
          {{ offline.online ? '后端已连接' : '离线模式（数据仍在本机）' }}
        </div>
        <button
          v-if="offline.pending || offline.needsAttention"
          class="side-sync"
          type="button"
          @click="openSyncPanel"
        >
          {{ offline.pending }} 条待补传<template v-if="offline.needsAttention">
            · {{ offline.needsAttention }} 条待处理
</template>
        </button>
        <div v-else>v0.6.0 · 变更集同步已就位（outbox 已对齐 /sync/push）</div>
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
        <RouterView v-slot="{ Component }">
          <Transition :css="false" mode="out-in" @enter="pageEnter" @leave="pageLeave">
            <component :is="Component" :key="route.path" />
          </Transition>
        </RouterView>
      </main>
    </div>

    <ToastHost />
    <CommandPalette />
    <ReportModal />
    <SyncPanel />
    <ConfettiHost />
  </div>
</template>
