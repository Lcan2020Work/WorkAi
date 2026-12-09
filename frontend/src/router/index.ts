import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'

import { NAV_SECTIONS } from '@/config/nav'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import { useAuthStore } from '@/stores/auth'

/** 已有真实视图的路径；其余导航项自动挂占位页（菜单不断链，也不假装能用）。 */
const READY_VIEWS: Record<string, RouteRecordRaw['component']> = {
  '/overview': () => import('@/views/DashboardView.vue'),
  '/tasks/today': () => import('@/views/LogsView.vue'),
  '/projects': () => import('@/views/ProjectsView.vue'),
  '/outcomes': () => import('@/views/OutcomesView.vue'),
  '/inbox': () => import('@/views/InboxView.vue'),
  '/materials': () => import('@/views/MaterialsView.vue'),
  '/files': () => import('@/views/FilesView.vue'),
  '/search': () => import('@/views/SearchView.vue'),
  '/schedule': () => import('@/views/ScheduleView.vue'),
  '/reviews/daily': () => import('@/views/ReviewDailyView.vue'),
  '/reports': () => import('@/views/ReportsView.vue'),
  '/insights': () => import('@/views/InsightsView.vue'),
  '/kb': () => import('@/views/KbView.vue'),
  '/experience': () => import('@/views/ExperienceView.vue'),
  '/assistant': () => import('@/views/AiView.vue'),
  '/automation': () => import('@/views/AutomationView.vue'),
  '/system/data': () => import('@/views/DataManageView.vue'),
  '/settings': () => import('@/views/SettingsView.vue'),
  '/me': () => import('@/views/MeView.vue'),
}

/** v0.5.0 的旧地址一律保留，升级到新 IA 后老链接和书签照样能用。 */
const LEGACY_REDIRECTS: RouteRecordRaw[] = [
  { path: '', redirect: '/overview' },
  { path: 'logs', redirect: '/tasks/today' },
  { path: 'ai', redirect: '/assistant' },
]

function navRoutes(): RouteRecordRaw[] {
  const routes: RouteRecordRaw[] = []
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) {
      // action 项（命令面板 / 报告 / 同步面板）不是页面，点击时在布局里分发动作
      if (item.action) continue
      const ready = READY_VIEWS[item.to]
      routes.push({
        path: item.to.replace(/^\//, ''),
        name: `nav${item.to.replace(/[^a-zA-Z0-9]/g, '-')}`,
        component: ready ?? (() => import('@/views/PlaceholderView.vue')),
        meta: {
          title: item.label,
          section: section.label,
          milestone: item.milestone,
          planned: item.planned,
        },
      })
    }
  }
  return routes
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    // 登录 / 改密 / 首位超管引导不进工作台布局：未登录时连侧栏信息都不应展示
    {
      path: '/setup',
      name: 'setup',
      component: () => import('@/views/SetupView.vue'),
      meta: { title: '初始化' },
    },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { title: '登录' },
    },
    {
      path: '/change-password',
      name: 'change-password',
      component: () => import('@/views/ChangePasswordView.vue'),
      meta: { title: '修改密码' },
    },
    {
      // 公开分享页（M3-D）：短链即凭据，匿名可读，不进工作台布局、不过登录守卫
      path: '/pub/:token',
      name: 'public-doc',
      component: () => import('@/views/PublicDocView.vue'),
      meta: { title: '公开分享' },
    },
    {
      path: '/',
      component: DefaultLayout,
      children: [...LEGACY_REDIRECTS, ...navRoutes()],
    },
  ],
})

/**
 * 登录守卫（M4a 前端对接）：只有明确 `auth_enabled=true` 才启用鉴权。
 *
 * - unknown（后端离线 / 尚未探测）：放行单机形态——离线优先是需求 13 硬约束，
 *   绝不能因为探测不到开关就把用户锁在登录页；
 * - needs_bootstrap（§2.4）：库中还没有任何非虚拟用户 → 一律先进 /setup；
 *   已有账号后再访问 /setup 按登录态回工作台或登录页；
 * - 无会话：除登录页外一律回 /login 并记住来源（?redirect=）；
 * - must_change_password：除改密页外一律先去改密（M-15）；
 * - 已有会话访问 /login：按状态回工作台或改密页。
 */
router.beforeEach(async (to) => {
  // 公开分享面（M3-D）：短链即凭据（SECURITY §六），匿名可读，不做登录拦截
  if (to.path.startsWith('/pub/')) return true
  const auth = useAuthStore()
  await auth.ensureModeLoaded()
  if (!auth.modeOn) return true

  // §2.4：首次启用登录且库中没有任何非虚拟用户 → 强制创建首位超级管理员，
  // 不登录不进主界面；探测失败（后端离线）不拦，保住离线优先。
  await auth.ensureBootstrapChecked()
  if (auth.setupNeeded) return to.path === '/setup' ? true : '/setup'
  if (to.path === '/setup') return auth.isAuthed ? auth.homePath : '/login'

  if (to.path === '/login') {
    if (!auth.isAuthed) return true
    return auth.mustChangePassword ? '/change-password' : auth.homePath
  }
  if (!auth.isAuthed) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (auth.mustChangePassword && to.path !== '/change-password') {
    return '/change-password'
  }
  return true
})

router.afterEach((to) => {
  const title = to.meta.title as string | undefined
  document.title = title ? `${title} · WorkAi` : 'WorkAi · 个人管理工作台'
})

export default router
