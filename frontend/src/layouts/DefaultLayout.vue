<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import CommandPalette from '@/components/business/CommandPalette.vue'
import NotificationBell from '@/components/business/NotificationBell.vue'
import QuickCapture from '@/components/business/QuickCapture.vue'
import ReportModal from '@/components/business/ReportModal.vue'
import SyncPanel from '@/components/business/SyncPanel.vue'
import ConfettiHost from '@/components/ui/ConfettiHost.vue'
import BootSequence from '@/components/ui/BootSequence.vue'
import HudAlertLog from '@/components/ui/HudAlertLog.vue'
import HudCaution from '@/components/ui/HudCaution.vue'
import HudKeymap from '@/components/ui/HudKeymap.vue'
import HoloHorizon from '@/components/ui/HoloHorizon.vue'
import ModeToggle from '@/components/ui/ModeToggle.vue'
import ParticleNebula from '@/components/ui/ParticleNebula.vue'
import ThemeToggle from '@/components/ui/ThemeToggle.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { useViewMode } from '@/composables/useViewMode'
import { useCockpitAlerts } from '@/composables/useCockpitAlerts'
import { useCockpitKeys } from '@/composables/useCockpitKeys'
import { LOGOUT_HINT, NAV_SECTIONS, type NavItem } from '@/config/nav'
import { useAlertHistoryStore } from '@/stores/alerts'
import { useAuthStore } from '@/stores/auth'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import { prettyDate, todayStr } from '@/utils/date'
import { ALERT_LOG_EVENT, openPalette, openSyncPanel } from '@/utils/fx'
import {
  EASE_OUT,
  getFxTier,
  gsap,
  modalEnter,
  modalLeave,
  pageEnter,
  pageLeave,
  prefersReducedMotion,
} from '@/utils/motion'

const route = useRoute()
const router = useRouter()
const offline = useOfflineStore()
const auth = useAuthStore()
const { mode } = useViewMode()
const title = computed(() => (route.meta.title as string) ?? 'WorkAi')
const subtitle = computed(() => `${prettyDate(todayStr())} · 本地优先的智能工作流`)

// 后端存活指示：网卡在线 ≠ 后端活着（代理 500 曾让侧栏误报「已连接」）
const backendState = computed(() => {
  if (!offline.online) return 'offline'
  if (offline.backendUp === false) return 'down'
  if (offline.backendUp === null) return 'probe'
  return 'up'
})
const backendLabel = computed(
  () =>
    ({
      up: '后端已连接',
      down: '后端未连接（数据在本机）',
      probe: '检测后端…',
      offline: '离线模式（数据仍在本机）',
    })[backendState.value],
)
// M4b-C：按登录角色过滤导航（item.roles 白名单；单机/未登录形态一律隐藏管理面）
const sections = computed(() => {
  const role = auth.session?.user.role ?? ''
  return NAV_SECTIONS.map((s) => ({
    ...s,
    items: s.items.filter((i) => !i.roles || (role !== '' && i.roles.includes(role))),
  })).filter((s) => s.items.length > 0)
})

/* 开机自检：驾驶舱每会话首启一次；off 级不挂载（组件内亦无动画依赖） */
const booted = ref(sessionStorage.getItem('workai:booted') === '1')
const showBoot = computed(
  () =>
    !booted.value && mode.value === 'cockpit' && getFxTier() !== 'off' && !prefersReducedMotion(),
)

function onBootDone() {
  booted.value = true
}

/* 九轮：驾驶舱键盘操控（单键直达灯条动作与舱内导航）+ KEY·MAP 操控表 */
const { keymapOpen } = useCockpitKeys()

/* 十轮：master 告警条跨页置顶，告警新增联动 alert 音效（composable 内 watch） */
const { alerts } = useCockpitAlerts()
const toast = useToastStore()

/* 十一轮：告警历史回放面板（L 键 / LOG 芯片）+ 本机持久化历史 */
const alertHistory = useAlertHistoryStore()
const alertLogOpen = ref(false)

function onAlertLogOpen() {
  alertLogOpen.value = true
}

// 告警态属性：cockpit 且有告警 → data-alert=1（地平线/舱框线转红）；nominal 或标准模式移除
watch(
  [alerts, mode],
  () => {
    if (mode.value === 'cockpit' && alerts.value.length)
      document.documentElement.dataset.alert = '1'
    else delete document.documentElement.dataset.alert
  },
  { immediate: true },
)

function onAlertSelect(key: string) {
  const hit = alerts.value.find((a) => a.key === key)
  if (!hit) return
  if (hit.action === 'sync') {
    void offline.flush(true).then(() => offline.refreshState())
    toast.push('同步指令已下达', 'info')
  } else {
    openSyncPanel()
  }
}

/** 注销（M4a / M4b-E）：确认框明示「只清令牌，本地库保留」（LOGOUT_HINT 单一真源）。 */
async function handleLogout() {
  if (!auth.modeOn) {
    toast.push('当前为单机模式（未启用登录），无需退出', 'info')
    return
  }
  if (!window.confirm(LOGOUT_HINT)) return
  await auth.logout()
  toast.push('已退出登录：本地数据完整保留', 'success')
  await router.replace('/login')
}

/** 部分导航项是动作（命令面板 / 同步面板 / 退出登录），不是路由。 */
function onNavClick(item: NavItem) {
  if (item.action === 'palette') return openPalette()
  if (item.action === 'sync') return openSyncPanel()
  if (item.action === 'logout') return void handleLogout()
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
    const sec = sections.value.find((s) => s.items.some((i) => i.to === path))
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
  window.addEventListener(ALERT_LOG_EVENT, onAlertLogOpen)
})

onBeforeUnmount(() => {
  navObserver?.disconnect()
  window.removeEventListener(ALERT_LOG_EVENT, onAlertLogOpen)
})

/* ---------- 显示模式切换：GSAP 扫光幕 + 面板重启 stagger ---------- */
const flashEl = ref<HTMLElement | null>(null)

watch(mode, () => {
  if (getFxTier() === 'off') return
  const flash = flashEl.value
  if (flash) {
    gsap
      .timeline({ overwrite: true })
      .set(flash, { backgroundPosition: '130% 0' })
      .to(flash, { opacity: 0.9, duration: 0.12, ease: 'power1.out' })
      .to(flash, { backgroundPosition: '-50% 0', duration: 0.5, ease: 'power2.inOut' }, '<')
      .to(flash, { opacity: 0, duration: 0.25, ease: 'power1.in' }, '-=0.15')
  }
  // 面板重启：当前页 reveal 元素快速重入场，模拟仪表重新上电
  const panels = document.querySelectorAll('.content [data-reveal]')
  if (panels.length) {
    gsap.fromTo(
      panels,
      { opacity: 0.3, y: 10 },
      {
        opacity: 1,
        y: 0,
        duration: 0.45,
        ease: EASE_OUT,
        stagger: 0.05,
        overwrite: true,
        clearProps: 'opacity,transform',
      },
    )
  }
})
</script>

<template>
  <div class="app-shell">
    <div class="aurora-bg" aria-hidden="true">
      <span class="aurora-blob b1"></span>
      <span class="aurora-blob b2"></span>
      <span class="aurora-blob b3"></span>
      <div class="grid-overlay"></div>
      <div class="noise-overlay"></div>
      <HoloHorizon v-if="mode === 'cockpit'" />
      <ParticleNebula v-else />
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
          <span :class="['status-dot', backendState !== 'up' && 'status-dot-off']"></span>
          {{ backendLabel }}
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
        <div v-else>v0.9.0 · 变更集同步已就位（outbox 已对齐 /sync/push）</div>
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
          <NotificationBell />
          <button class="kbd-chip" type="button" title="命令面板" @click="openPalette">
            Ctrl K
          </button>
          <ModeToggle />
          <ThemeToggle />
        </div>
      </header>

      <main class="content">
        <HudCaution
          v-if="mode === 'cockpit' && alerts.length"
          :alerts="alerts"
          :history-count="alertHistory.entries.length"
          @select="onAlertSelect"
          @open-log="alertLogOpen = true"
        />
        <RouterView v-slot="{ Component }">
          <Transition :css="false" mode="out-in" @enter="pageEnter" @leave="pageLeave">
            <component :is="Component" :key="route.path" />
          </Transition>
        </RouterView>
      </main>
    </div>

    <BootSequence v-if="showBoot" @done="onBootDone" />
    <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
      <HudKeymap v-if="keymapOpen && mode === 'cockpit'" @close="keymapOpen = false" />
    </Transition>
    <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
      <HudAlertLog
        v-if="alertLogOpen && mode === 'cockpit'"
        :entries="alertHistory.entries"
        @close="alertLogOpen = false"
        @clear="alertHistory.clear()"
      />
    </Transition>
    <ToastHost />
    <CommandPalette />
    <QuickCapture />
    <ReportModal />
    <SyncPanel />
    <ConfettiHost />
    <div ref="flashEl" class="mode-flash" aria-hidden="true"></div>
  </div>
</template>
