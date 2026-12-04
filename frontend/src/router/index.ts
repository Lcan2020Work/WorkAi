import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'

import { NAV_SECTIONS } from '@/config/nav'
import DefaultLayout from '@/layouts/DefaultLayout.vue'

/** 已有真实视图的路径；其余导航项自动挂占位页（菜单不断链，也不假装能用）。 */
const READY_VIEWS: Record<string, RouteRecordRaw['component']> = {
  '/overview': () => import('@/views/DashboardView.vue'),
  '/tasks/today': () => import('@/views/LogsView.vue'),
  '/projects': () => import('@/views/ProjectsView.vue'),
  '/outcomes': () => import('@/views/OutcomesView.vue'),
  '/assistant': () => import('@/views/AiView.vue'),
  '/automation': () => import('@/views/AutomationView.vue'),
  '/settings': () => import('@/views/SettingsView.vue'),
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
    {
      path: '/',
      component: DefaultLayout,
      children: [...LEGACY_REDIRECTS, ...navRoutes()],
    },
  ],
})

router.afterEach((to) => {
  const title = to.meta.title as string | undefined
  document.title = title ? `${title} · WorkAi` : 'WorkAi · 个人管理工作台'
})

export default router
