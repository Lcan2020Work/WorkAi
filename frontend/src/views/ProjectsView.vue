<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import Segmented from '@/components/ui/Segmented.vue'
import SigScope from '@/components/ui/SigScope.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { listProjects } from '@/api/projects'
import { usePageKeys } from '@/composables/useCockpitKeys'
import { bridgeMessage, useDesktopBridge } from '@/composables/useDesktopBridge'
import { useReveal } from '@/composables/useReveal'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { HudSegment, ScopeItem } from '@/types/hud'
import type { Project } from '@/types/project'
import { prettyDate, prettyDateTime } from '@/utils/date'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { formatDuration } from '@/utils/logMeta'
import { fadeEnter, fadeLeave } from '@/utils/motion'

/**
 * 项目管理页（M1 B4，工作中心 §四.10）：**只读**真页，替换占位页。
 *
 * 数据源 `GET /projects`，默认 `status=active` + `recent_first=true`——与首屏
 * 项目卡完全同口径，所以本页条数与卡片 count 应当相等（§八.2 锚点 2）。
 * 不分页：`meta.total` 恒等于条数（§四.4），「共 N 条」直接用 total。
 *
 * **零写入口**（写接口留 M2）：不放建/改/归档按钮，建项目仍靠任务挂靠时服务端隐式
 * 创建。**「打开目录」M2-C 已解禁**：`available && root_path` 双条件才可点（LOCAL-BRIDGE
 * §九）——桥不可用（Web/APP）或项目未绑定目录时置灰，并在 title 里写明原因。
 *
 * 两条展示口径（已定案，不得自行改）：
 * - `progress=null`（无分母）显「—」绝不显 0%（TD-27）；
 * - `overdue_count` 文案「超期未交付」（D-6：COALESCE(due_date, work_date) 尺），
 *   与待办卡「欠账」（work_date 尺）不同谓词，禁止互相对账。
 */
const toast = useToastStore()
const offline = useOfflineStore()
const { mode: viewMode } = useViewMode()
const { bridge, available, audit } = useDesktopBridge()
const isCockpit = computed(() => viewMode.value === 'cockpit')

const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)

type Scope = 'active' | 'paused' | 'archived' | 'all'
const scope = ref<Scope>('active')
const scopeOptions: { value: Scope; label: string }[] = [
  { value: 'active', label: '进行中' },
  { value: 'paused', label: '暂停' },
  { value: 'archived', label: '已归档' },
  { value: 'all', label: '全部' },
]

const rows = ref<Project[]>([])
const total = ref(0)
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const page = await listProjects(
      scope.value === 'all'
        ? { include_archived: true, recent_first: true }
        : { status: scope.value, recent_first: true },
    )
    rows.value = page.items
    total.value = page.total
  } catch (err) {
    toast.push(err instanceof Error ? err.message : '加载失败', 'danger')
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())
watch(scope, () => void load())

/**
 * 状态标签/配色单一源（目前仅本页一个消费点，出现第二处时再抽 utils，
 * taskMeta 同款纪律）。tone 复用 status-badge 既有配色。
 */
const PROJECT_STATUS_META: Record<string, { label: string; tone: string }> = {
  active: { label: '进行中', tone: 'cyan' },
  paused: { label: '暂停', tone: 'amber' },
  archived: { label: '归档', tone: 'slate' },
}
function statusMeta(s: string): { label: string; tone: string } {
  return PROJECT_STATUS_META[s] ?? { label: s, tone: 'slate' }
}

/** 打开目录（M2-C）：桥不可用或未绑定目录时按钮置灰，原因写进 title。 */
function openDirTitle(p: Project): string {
  if (!available) return '桌面端可用（文件桥属桌面端能力，D-17）'
  if (!p.root_path) return '该项目未绑定目录（root_path 为空）'
  return `在系统文件管理器中打开：${p.root_path}`
}

async function openProjectDir(p: Project) {
  const b = bridge
  if (!b || !p.root_path) return
  const res = await b.fs.openPath(p.root_path)
  audit({
    op: 'open-path',
    result: res.ok ? 'ok' : 'denied',
    code: res.ok ? null : res.code,
    root_label: p.name,
    rel_path: '',
  })
  if (!res.ok) toast.push(bridgeMessage(res.code), 'danger')
}

/** null（无分母）与 0（有分母没做完）必须分开：前者「—」，后者 0%（TD-27）。 */
function progressText(p: Project): string {
  const r = p.stats?.progress
  return r == null ? '—' : `${Math.round(r * 100)}%`
}
function progressWidth(p: Project): string {
  const r = p.stats?.progress
  return r == null ? '0%' : `${r * 100}%`
}

const statusCounts = computed(() => {
  const acc = { active: 0, paused: 0, archived: 0 }
  for (const p of rows.value) if (p.status in acc) acc[p.status as keyof typeof acc] += 1
  return acc
})
const scopeItems = computed<ScopeItem[]>(() => [
  { key: 'active', label: '进行中', tone: 'primary', count: statusCounts.value.active },
  { key: 'paused', label: '暂停', tone: 'warning', count: statusCounts.value.paused },
  { key: 'archived', label: '归档', tone: 'neutral', count: statusCounts.value.archived },
])

/** 超期未交付合计（D-6 尺）：任一行没算（null）就整体显「—」，不拿部分和冒充。 */
const overdueKnown = computed(() => rows.value.every((p) => p.stats?.overdue_count != null))
const overdueTotal = computed(() =>
  rows.value.reduce((a, p) => a + (p.stats?.overdue_count ?? 0), 0),
)

const linkOk = computed(() => offline.online && offline.backendUp !== false)
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  { key: 'prj', label: `PRJ·${total.value}`, title: '当前范围项目数（不分页，total==条数）' },
  {
    key: 'over',
    label: `OVER·${overdueKnown.value ? overdueTotal.value : '—'}`,
    tone: overdueKnown.value && overdueTotal.value > 0 ? 'bad' : undefined,
    title: '超期未交付合计（COALESCE(due_date, work_date) 尺，与待办卡「欠账」不同谓词，禁止对账）',
  },
  {
    key: 'outbox',
    label: `OUTBOX·${offline.pending}`,
    tone: offline.pending ? 'warn' : undefined,
    action: true,
    title: '打开同步面板',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') void offline.flush(true).then(() => offline.refreshState())
  else if (key === 'outbox') window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
}

usePageKeys({
  '1': () => {
    scope.value = 'active'
  },
  '2': () => {
    scope.value = 'paused'
  },
  '3': () => {
    scope.value = 'archived'
  },
  '4': () => {
    scope.value = 'all'
  },
})
</script>

<template>
  <div ref="pageEl" class="flex flex-col gap-6" data-reveal-root>
    <GlassCard :level="1" class="p-5" data-reveal>
      <div class="flex flex-wrap items-end gap-4">
        <div>
          <span class="field-label">状态</span>
          <Segmented v-model="scope" :options="scopeOptions" />
        </div>
        <button class="btn-glow btn-ghost btn-sm" type="button" :disabled="loading" @click="load">
          刷新
        </button>
        <p class="m-0 ml-auto text-xs text-[var(--text-muted)]">
          只读 · 写接口属 M2：建项目仍靠任务挂靠时隐式创建；默认口径与首屏项目卡一致（active）；
          打开目录需桌面端
        </p>
      </div>
    </GlassCard>

    <div v-if="isCockpit" class="page-hud">
      <SigScope :items="scopeItems" label="PRJ·SCOPE" />
      <HudSysbar :segments="sysSegments" @select="onSysSelect" />
    </div>

    <GlassCard :level="2" class="p-6" data-reveal>
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">项目 · 只读</h3>
        <span class="zone-meta">共 {{ total }} 条</span>
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="88px" />
        <Skeleton height="88px" />
        <Skeleton height="88px" />
      </div>
      <div v-else-if="!rows.length" class="empty-state">
        <p class="m-0">
          {{
            scope === 'active'
              ? '没有进行中的项目——建项目仍靠任务挂靠时隐式创建（写接口属 M2）'
              : scope === 'paused'
                ? '没有暂停的项目'
                : scope === 'archived'
                  ? '没有已归档的项目'
                  : '还没有项目'
          }}
        </p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="rows.length" key="list" class="flex flex-col gap-2">
          <div
            v-for="(p, i) in rows"
            :key="p.id"
            class="project-row stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <div class="project-main">
              <span :class="['status-badge', `tone-${statusMeta(p.status).tone}`]">
                {{ statusMeta(p.status).label }}
              </span>
              <span class="project-name">{{ p.name }}</span>
              <span v-if="p.code" class="chip due-chip">{{ p.code }}</span>
              <span
                v-if="p.stats?.overdue_count"
                class="chip due-chip project-overdue"
                title="COALESCE(due_date, work_date) < 今天（D-6「超期未交付」尺，与待办卡「欠账」不同谓词）"
              >
                超期未交付 {{ p.stats.overdue_count }}
              </span>
              <button
                class="btn-glow btn-ghost btn-sm ml-auto"
                type="button"
                :disabled="!available || !p.root_path"
                :title="openDirTitle(p)"
                @click="openProjectDir(p)"
              >
                打开目录
              </button>
            </div>
            <p v-if="p.description" class="project-desc">{{ p.description }}</p>
            <div class="project-progress">
              <div class="project-track">
                <i :style="{ width: progressWidth(p) }"></i>
              </div>
              <span class="project-pct">{{ progressText(p) }}</span>
            </div>
            <div class="project-meta">
              <span
                >任务 <b>{{ p.stats ? `${p.stats.done}/${p.stats.total}` : '—' }}</b></span
              >
              <span
                >进行中 <b>{{ p.stats?.doing ?? '—' }}</b></span
              >
              <span
                >阻塞 <b>{{ p.stats?.blocked ?? '—' }}</b></span
              >
              <!-- spent_min 含 note/archived（TD-27 取舍），与进度分母口径不同属设计 -->
              <span
                >投入 <b>{{ p.stats ? formatDuration(p.stats.spent_min) || '0m' : '—' }}</b></span
              >
              <span
                >超期未交付 <b>{{ p.stats?.overdue_count ?? '—' }}</b></span
              >
              <span v-if="p.target_date">目标 {{ prettyDate(p.target_date) }}</span>
              <span v-if="p.updated_at">更新 {{ prettyDateTime(p.updated_at) }}</span>
            </div>
          </div>
        </div>
      </Transition>
    </GlassCard>
  </div>
</template>
