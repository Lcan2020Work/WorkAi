<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { fetchMembersToday } from '@/api/insights'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import { prettyDateTime } from '@/utils/date'
import type { InsightMember } from '@/types/insights'

/**
 * 组内看板（M4b-C，AI助手与数据管理 §5.1）。
 *
 * 口径纪律：数字全部来自 `GET /insights/members/today`，服务端复用 /overview
 * 同一谓词（done_between / open_until 欠账 / focus_on）——本页不做任何本地聚合，
 * 顶部汇总行只是对已返回数组求和（展示用，不参与对账）。
 *
 * 空态：组长无组可依时服务端回空列表 + meta.note='no_group'（绝不退化成全员）；
 * member 访问 → 403（nav 已按 roles 隐藏入口，这里是纵深防御的第二层）。
 */
const toast = useToastStore()
const offline = useOfflineStore()

const members = ref<InsightMember[]>([])
const note = ref<string | null>(null)
const loading = ref(false)
const loaded = ref(false)

const linkOk = computed(() => offline.online && offline.backendUp !== false)

const ROLE_LABEL: Record<string, string> = {
  member: '成员',
  leader: '组长',
  boss: 'BOSS',
  admin: '管理员',
  super_admin: '超管',
}

const totals = computed(() => ({
  done: members.value.reduce((n, m) => n + m.done_today, 0),
  overdue: members.value.reduce((n, m) => n + m.open_overdue, 0),
  focus: members.value.reduce((n, m) => n + m.focus_min_today, 0),
  reviewed: members.value.filter((m) => m.review_submitted_today).length,
}))

async function load() {
  if (loading.value) return
  if (!linkOk.value) {
    toast.push('看板需联网（服务端聚合今日数据，不进离线协议）', 'info')
    return
  }
  loading.value = true
  try {
    const payload = await fetchMembersToday()
    members.value = payload.data ?? []
    note.value = payload.meta?.note ?? null
    loaded.value = true
  } catch (err) {
    toast.pushError(err, '看板加载失败')
  } finally {
    loading.value = false
  }
}

function initial(m: InsightMember): string {
  const name = m.display_name || m.username || '?'
  return name.slice(0, 1).toUpperCase()
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <div>
          <h3 class="m-0 text-base font-semibold">组内看板 · 今日</h3>
          <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
            数字与「工作总览」同谓词：完成 = 今日完成区间（COALESCE(completed_at,
            updated_at)）、逾期 = 未完结且工作日早于今天、专注 = 当日投入分钟。
          </p>
        </div>
        <button
          class="btn-glow btn-primary btn-sm ml-auto"
          type="button"
          :disabled="loading || !linkOk"
          @click="load"
        >
          {{ loading ? '刷新中…' : loaded ? '刷新' : '加载看板' }}
        </button>
      </div>
      <p v-if="!linkOk" class="m-0 mt-2 text-xs text-[var(--warning)]">
        当前离线：看板需联网（服务端聚合，不进离线协议）。
      </p>
      <div
        v-else-if="loaded && members.length"
        class="mt-3 flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]"
      >
        <span class="status-badge tone-slate">{{ members.length }} 人</span>
        <span class="status-badge tone-emerald">完成 {{ totals.done }}</span>
        <span class="status-badge tone-amber">逾期 {{ totals.overdue }}</span>
        <span class="status-badge tone-cyan">专注 {{ totals.focus }} 分钟</span>
        <span class="status-badge tone-slate">
          复盘已成稿 {{ totals.reviewed }}/{{ members.length }}
        </span>
      </div>
    </GlassCard>

    <GlassCard v-if="loading && !loaded" :level="2" class="p-6">
      <div class="flex flex-col gap-3">
        <Skeleton height="22px" />
        <Skeleton height="120px" />
      </div>
    </GlassCard>

    <GlassCard v-else-if="note === 'no_group'" :level="2" class="p-6">
      <div class="empty-state">
        <p class="m-0">你的账号还没有挂靠任何组</p>
        <p class="m-0 text-xs">
          看板按「我任组长的组 ∪ 我作为成员的组」聚合；请管理员在「数据管理 → 组管理」
          里把成员加入你的组后再刷新（绝不退化成全员视图）。
        </p>
      </div>
    </GlassCard>

    <GlassCard v-else-if="loaded && !members.length" :level="2" class="p-6">
      <div class="empty-state">
        <p class="m-0">组内暂时没有可展示的成员</p>
        <p class="m-0 text-xs">成员需为启用状态且非单机占位账号；加人后点右上「刷新」。</p>
      </div>
    </GlassCard>

    <div v-else-if="loaded" class="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      <GlassCard v-for="m in members" :key="m.user_id" :level="2" class="p-5">
        <div class="flex items-center gap-3">
          <span class="glow-orb h-9 w-9 text-sm font-bold">{{ initial(m) }}</span>
          <div class="min-w-0 flex-1">
            <div class="truncate text-sm font-semibold">
              {{ m.display_name || m.username }}
            </div>
            <div class="truncate text-[11px] text-[var(--text-muted)]">@{{ m.username }}</div>
          </div>
          <span class="status-badge tone-slate">{{ ROLE_LABEL[m.role] ?? m.role }}</span>
        </div>

        <div class="mt-4 grid grid-cols-3 gap-2 text-center">
          <div class="rounded-lg border border-[var(--border)] px-2 py-2">
            <div class="text-lg font-bold">{{ m.done_today }}</div>
            <div class="text-[11px] text-[var(--text-muted)]">今日完成</div>
          </div>
          <div class="rounded-lg border border-[var(--border)] px-2 py-2">
            <div
              class="text-lg font-bold"
              :class="m.open_overdue > 0 ? 'text-[var(--warning)]' : ''"
            >
              {{ m.open_overdue }}
            </div>
            <div class="text-[11px] text-[var(--text-muted)]">逾期欠账</div>
          </div>
          <div class="rounded-lg border border-[var(--border)] px-2 py-2">
            <div class="text-lg font-bold">{{ m.focus_min_today }}</div>
            <div class="text-[11px] text-[var(--text-muted)]">专注分钟</div>
          </div>
        </div>

        <div class="mt-4 flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
          <span
            class="status-badge"
            :class="m.review_submitted_today ? 'tone-emerald' : 'tone-amber'"
          >
            {{ m.review_submitted_today ? '今日复盘已成稿' : '今日复盘未写' }}
          </span>
          <span class="ml-auto truncate">
            最后活动 {{ m.last_activity_at ? prettyDateTime(m.last_activity_at) : '—' }}
          </span>
        </div>
      </GlassCard>
    </div>
  </div>
</template>