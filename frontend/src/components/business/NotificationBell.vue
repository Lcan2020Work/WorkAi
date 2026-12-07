<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '@/api/notifications'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { AppNotification } from '@/types/search'
import { prettyDateTime } from '@/utils/date'

/**
 * 提醒铃铛（M2-D，TD-07）。
 *
 * 口径（信息管理 §八）：M2 只做「落库 + 可读」——**不做定时推送、弹窗或声音**。
 * 提醒来自自动化规则命中 `notify` 动作；本组件是拉取式的：
 * 挂载拉一次、打开面板刷新一次、已读动作后就地更新。
 *
 * 离线时不请求（后端不可达）：保留角标最后读数并标注，不弹错。
 */
const offline = useOfflineStore()
const toast = useToastStore()

const open = ref(false)
const loading = ref(false)
const items = ref<AppNotification[]>([])
const unread = ref(0)
const rootEl = ref<HTMLElement | null>(null)

const online = computed(() => offline.online && offline.backendUp !== false)

async function refresh() {
  if (!online.value || loading.value) return
  loading.value = true
  try {
    const data = await listNotifications({ limit: 50 })
    if (data) {
      items.value = data.items
      unread.value = data.unread
    }
  } catch {
    // 铃铛是辅助入口：拉取失败不打扰，角标保留上次读数
  } finally {
    loading.value = false
  }
}

async function toggle() {
  open.value = !open.value
  if (open.value) await refresh()
}

async function readOne(n: AppNotification) {
  if (n.read_at) return
  try {
    const updated = await markNotificationRead(n.id)
    n.read_at = updated?.read_at ?? new Date().toISOString()
    unread.value = Math.max(0, unread.value - 1)
  } catch (err) {
    toast.pushError(err, '标记已读失败')
  }
}

async function readAll() {
  try {
    await markAllNotificationsRead()
    const now = new Date().toISOString()
    items.value.forEach((n) => (n.read_at = n.read_at ?? now))
    unread.value = 0
    toast.push('已全部标记为已读', 'info')
  } catch (err) {
    toast.pushError(err, '操作失败')
  }
}

function onDocClick(e: MouseEvent) {
  if (open.value && rootEl.value && !rootEl.value.contains(e.target as Node)) open.value = false
}

onMounted(() => {
  void refresh()
  document.addEventListener('click', onDocClick)
})

onBeforeUnmount(() => document.removeEventListener('click', onDocClick))
</script>

<template>
  <div ref="rootEl" class="notify-root">
    <button
      class="sync-pill"
      type="button"
      title="提醒中心"
      :aria-expanded="open"
      @click="toggle"
    >
      <svg
        width="15"
        height="15"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M18 9a6 6 0 1 0-12 0c0 6-2 7-2 7h16s-2-1-2-7M10 20a2.4 2.4 0 0 0 4 0" />
      </svg>
      提醒
      <span v-if="unread" class="sync-badge">{{ unread > 99 ? '99+' : unread }}</span>
    </button>

    <Transition :css="false" appear>
      <div v-if="open" class="notify-panel glass-2">
        <header class="flex items-center gap-2">
          <strong class="flex-1">提醒中心</strong>
          <button
            class="kind-btn"
            type="button"
            :disabled="!unread || !online"
            @click="readAll"
          >
            全部已读
          </button>
        </header>

        <p v-if="!online" class="m-0 text-xs text-[var(--text-muted)]">当前离线：显示上次拉取的提醒</p>
        <p v-else-if="loading && !items.length" class="m-0 text-xs text-[var(--text-muted)]">加载中…</p>
        <p v-else-if="!items.length" class="m-0 text-xs text-[var(--text-muted)]">
          还没有提醒——自动化规则命中「通知」动作时会出现在这里。
        </p>

        <ul v-else class="notify-list m-0">
          <li
            v-for="n in items"
            :key="n.id"
            :class="['notify-item', { unread: !n.read_at }]"
            @click="readOne(n)"
          >
            <span :class="['status-dot', n.read_at ? 'status-dot-off' : '']"></span>
            <div class="min-w-0 flex-1">
              <div class="notify-title">{{ n.title }}</div>
              <div v-if="n.body" class="notify-body">{{ n.body }}</div>
            </div>
            <span class="notify-time">
              {{ n.created_at ? prettyDateTime(n.created_at) : '' }}
            </span>
          </li>
        </ul>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.notify-root {
  position: relative;
}

.notify-panel {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: min(380px, calc(100vw - 32px));
  max-height: 420px;
  padding: 14px;
  overflow: auto;
}

.notify-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 0;
  list-style: none;
}

.notify-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  cursor: pointer;
}

.notify-item:hover {
  border-color: var(--border-subtle);
  background: color-mix(in srgb, var(--text-primary) 4%, transparent);
}

.notify-item.unread {
  background: color-mix(in srgb, var(--accent) 7%, transparent);
}

.notify-title {
  font-size: 13px;
  line-height: 1.4;
}

.notify-body {
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--text-muted);
}

.notify-time {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-muted);
}
</style>