<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  addReviewComment,
  listReviewComments,
  listReviews,
  markReviewReviewed,
  submitReview,
} from '@/api/growth'
import { generateReport, type ReportKind, type ReportResult } from '@/api/reports'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useAuthStore } from '@/stores/auth'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import { prettyDate, prettyDateTime, todayStr } from '@/utils/date'
import { downloadMarkdown, reportFileName } from '@/utils/reportMarkdown'
import type { Review, ReviewComment, ReviewKind as ReviewFlowKind } from '@/types/growth'

/**
 * 周报 / 月报页（M3-C，知识库与度量 §五 / 工作中心.md §八.1）。
 *
 * 数据口径：`POST /reports/generate` 聚合**任务事实**（done_between / focus_between /
 * open_until，与 /overview 首屏卡片同款谓词）+ 同周期复盘**摘录** → Markdown。
 * 报告不落库：复盘已存 reviews，报告是事实的即时视图——页面上的编辑只存在于内存，
 * 复制 / 导出 .md 即交付物；刷新重生成按最新事实重算。
 *
 * 周报提交 / 批注（M4b-C §5.2）：提交对象是**同周期 weekly/monthly 复盘行**而不是
 * 报告文本（报告不落库）——状态机 draft → final → submitted → reviewed 挂在该行上；
 * 提交要求 status=final（服务端 REVIEW_SUBMIT_REQUIRES_FINAL），提交后强制转组内
 * 可见并通知组长；组长首条批注自动置 reviewed。日报无提交链路（flowKind=null 不显示）。
 *
 * 离线纪律（与 ReviewDailyView / ReportModal 同款）：generate 是命令型端点
 * （依赖服务端聚合），离线置灰，不进 offline 协议。
 */
const route = useRoute()
const router = useRouter()
const toast = useToastStore()
const offline = useOfflineStore()
const auth = useAuthStore()

const KIND_META: { key: ReportKind; label: string; range: string }[] = [
  { key: 'day', label: '日报', range: '当日' },
  { key: 'week', label: '周报', range: '本周（周一 ~ 周日）' },
  { key: 'month', label: '月报', range: '本月（整月）' },
]

function readKindFromQuery(): ReportKind {
  const q = route.query.kind
  return q === 'week' || q === 'month' ? q : 'day'
}

const kind = ref<ReportKind>(readKindFromQuery())
const anchor = ref(todayStr())
const result = ref<ReportResult | null>(null)
const markdown = ref('')
const busy = ref(false)

const linkOk = computed(() => offline.online && offline.backendUp !== false)
/** 编辑后的正文与服务端生成结果不一致（提示「未导出的修改只在本页」）。 */
const edited = computed(() => Boolean(result.value) && markdown.value !== result.value?.markdown)

/* ---------- 周报提交与批注（M4b-C §5.2）：状态机挂在同周期复盘行上 ---------- */
const flowReview = ref<Review | null>(null)
const comments = ref<ReviewComment[]>([])
const flowBusy = ref(false)
const commentBody = ref('')
const commentBusy = ref(false)

/** 报告档位 → 复盘档位（周报↔weekly、月报↔monthly；日报不参与提交）。 */
const flowKind = computed<ReviewFlowKind | null>(() => {
  if (kind.value === 'week') return 'weekly'
  if (kind.value === 'month') return 'monthly'
  return null
})

const flowStatus = computed(() => flowReview.value?.status ?? null)
const canSubmit = computed(() => flowStatus.value === 'final' && linkOk.value)
const showComments = computed(
  () => flowStatus.value === 'submitted' || flowStatus.value === 'reviewed',
)
const isOwner = computed(
  () =>
    Boolean(auth.session?.user) && flowReview.value?.owner_id === auth.session?.user.id,
)
/** 批注写入口：仅组长（后端 report:review(group)），且不能批注自己的稿。 */
const canComment = computed(
  () => showComments.value && auth.session?.user?.role === 'leader' && !isOwner.value,
)
const canMarkReviewed = computed(() => canComment.value && flowStatus.value === 'submitted')

const currentMeta = computed(() => KIND_META.find((m) => m.key === kind.value) ?? KIND_META[0])

const periodLabel = computed(() => {
  const r = result.value
  if (!r) return ''
  return r.period_start === r.period_end
    ? prettyDate(r.period_start)
    : `${prettyDate(r.period_start)} ~ ${prettyDate(r.period_end)}`
})

/** has_review=false 时的补复盘入口：日报直达当日；周报 / 月报暂无专属页，先进每日复盘。 */
const reviewLink = computed(() => {
  const r = result.value
  return r?.kind === 'day' ? `/reviews/daily?date=${r.period_start}` : '/reviews/daily'
})

async function generate() {
  if (busy.value) return
  if (!linkOk.value) {
    toast.push('生成报告需联网（服务端聚合任务事实与复盘，不进离线协议）', 'info')
    return
  }
  busy.value = true
  try {
    const data = await generateReport(kind.value, anchor.value || undefined)
    result.value = data
    markdown.value = data.markdown
    if (!data.has_review) {
      toast.push('同周期还没有复盘：已按任务事实出稿，可去补复盘后重新生成', 'info')
    }
    await loadFlow()
  } catch (err) {
    toast.pushError(err, '报告生成失败')
  } finally {
    busy.value = false
  }
}

async function switchKind(next: ReportKind) {
  if (kind.value === next) return
  kind.value = next
  result.value = null
  markdown.value = ''
  flowReview.value = null
  comments.value = []
  void router.replace({ query: { ...route.query, kind: next } })
  if (linkOk.value) await generate()
}

async function copy() {
  try {
    await navigator.clipboard.writeText(markdown.value)
    toast.push('报告已复制到剪贴板')
  } catch {
    toast.push('复制失败（浏览器剪贴板权限受限）', 'danger')
  }
}

function exportMd() {
  const r = result.value
  if (!r || !markdown.value.trim()) return
  downloadMarkdown(reportFileName(r.kind, r.period_start), markdown.value)
  toast.push('已导出 .md 文件')
}

/** 拉同周期复盘行 + 批注（批注区是增强路径：失败静默，不挡报告主体）。 */
async function loadFlow() {
  const r = result.value
  const fk = flowKind.value
  flowReview.value = null
  comments.value = []
  if (!r || !fk) return
  try {
    const page = await listReviews({
      kind: fk,
      date_from: r.period_start,
      date_to: r.period_start,
      size: 1,
    })
    flowReview.value = page.items[0] ?? null
    const st = flowReview.value?.status
    if (flowReview.value && (st === 'submitted' || st === 'reviewed')) {
      comments.value = await listReviewComments(flowReview.value.id)
    }
  } catch {
    /* 非关键路径：拿不到就先不显示提交/批注区，报告本身照常可用 */
  }
}

async function submitToLeader() {
  const rv = flowReview.value
  if (!rv || flowBusy.value) return
  const label = rv.kind === 'weekly' ? '周报' : '月报'
  if (!window.confirm(`提交后该${label}对组内可见并通知组长，确认提交？`)) return
  flowBusy.value = true
  try {
    const updated = await submitReview(rv.id)
    if (updated) flowReview.value = updated
    toast.push('已提交给组长（组内可见）', 'success')
    await loadFlow()
  } catch (err) {
    toast.pushError(err, '提交失败')
  } finally {
    flowBusy.value = false
  }
}

async function markReviewed() {
  const rv = flowReview.value
  if (!rv || flowBusy.value) return
  flowBusy.value = true
  try {
    const updated = await markReviewReviewed(rv.id)
    if (updated) flowReview.value = updated
    toast.push('已标记已阅')
  } catch (err) {
    toast.pushError(err, '标记失败')
  } finally {
    flowBusy.value = false
  }
}

async function postComment() {
  const rv = flowReview.value
  const body = commentBody.value.trim()
  if (!rv || !body || commentBusy.value) return
  commentBusy.value = true
  try {
    const created = await addReviewComment(rv.id, body)
    if (created) comments.value.push(created)
    commentBody.value = ''
    if (flowStatus.value === 'submitted') {
      // 首条批注服务端自动置 reviewed：重拉该行对齐状态（不靠本地猜）
      const page = await listReviews({
        kind: rv.kind,
        date_from: rv.period_start,
        date_to: rv.period_start,
        size: 1,
      })
      flowReview.value = page.items[0] ?? flowReview.value
    }
    toast.push('批注已发送')
  } catch (err) {
    toast.pushError(err, '批注发送失败')
  } finally {
    commentBusy.value = false
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <!-- 档位与周期定位 -->
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <div class="segmented">
          <button
            v-for="meta in KIND_META"
            :key="meta.key"
            type="button"
            :class="{ active: kind === meta.key }"
            @click="switchKind(meta.key)"
          >
            {{ meta.label }}
          </button>
        </div>
        <label class="flex items-center gap-2 text-xs text-[var(--text-muted)]">
          周期定位
          <input v-model="anchor" type="date" class="field-input" style="width: 160px" />
        </label>
        <span
          v-if="result"
          class="status-badge"
          :class="result.source === 'model' ? 'tone-cyan' : 'tone-slate'"
        >
          {{ result.source === 'model' ? '模型生成' : '本地规则' }}
        </span>
        <span v-if="edited" class="chip due-chip" title="编辑只在本页，复制 / 导出后生效">
          已手动编辑
        </span>
        <button
          class="btn-glow btn-primary btn-sm ml-auto"
          type="button"
          :disabled="busy || !linkOk"
          :title="linkOk ? '按任务事实 + 同周期复盘摘录重新生成' : '生成报告需联网（不进离线协议）'"
          @click="generate"
        >
          {{ busy ? '生成中…' : result ? '重新生成' : '生成报告' }}
        </button>
      </div>
      <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
        {{ currentMeta.range }}：数字只来自任务事实（与首屏卡片同谓词），复盘按四栏摘录嵌入；
        没有复盘也能出稿。报告不落库，复制 / 导出 .md 即交付物。
      </p>
      <p v-if="!linkOk" class="m-0 mt-2 text-xs text-[var(--warning)]">
        当前离线：生成报告需联网（服务端聚合，不进离线协议）。
      </p>
    </GlassCard>

    <GlassCard v-if="busy && !result" :level="2" class="p-6">
      <div class="flex flex-col gap-3">
        <Skeleton height="24px" />
        <Skeleton height="220px" />
      </div>
    </GlassCard>

    <GlassCard v-else-if="!result" :level="2" class="p-6">
      <div class="empty-state">
        <p class="m-0">还没有生成{{ currentMeta.label }}</p>
        <p class="m-0 text-xs">
          点右上「生成报告」聚合任务事实与复盘摘录；周期定位可选任意历史日期回放。
        </p>
      </div>
    </GlassCard>

    <template v-else>
      <!-- 周期与复盘状态 -->
      <div class="flex flex-wrap items-center gap-3">
        <span class="text-base font-semibold">{{ currentMeta.label }} · {{ periodLabel }}</span>
        <span v-if="result.has_review" class="status-badge tone-emerald">已含复盘摘录</span>
        <router-link
          v-else
          :to="reviewLink"
          class="status-badge tone-amber"
          title="该周期还没有复盘：报告已按任务事实出稿"
        >
          尚无复盘 · 去补
        </router-link>
        <!-- 周报提交状态（M4b-C §5.2）：挂在同周期复盘行上，日报无此链路 -->
        <template v-if="flowKind">
          <span v-if="flowStatus === 'submitted'" class="status-badge tone-cyan">
            已提交给组长 · 待批注
          </span>
          <span v-else-if="flowStatus === 'reviewed'" class="status-badge tone-emerald">
            组长已批注
          </span>
          <button
            v-else-if="flowStatus === 'final'"
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="flowBusy || !canSubmit"
            :title="linkOk ? '提交后该复盘转组内可见并通知组长' : '提交需联网'"
            @click="submitToLeader"
          >
            {{ flowBusy ? '提交中…' : '提交给组长' }}
          </button>
          <router-link
            v-else-if="flowStatus === 'draft'"
            to="/reviews/daily"
            class="status-badge tone-amber"
            title="同周期复盘还没定稿：定稿后才能提交（周/月复盘暂无专属编辑页）"
          >
            复盘未定稿 · 去定稿
          </router-link>
        </template>
        <span class="ml-auto text-xs text-[var(--text-muted)]">
          编辑只在本页生效，交付请复制或导出 .md
        </span>
      </div>

      <!-- 报告正文（可编辑） -->
      <GlassCard :level="2" class="p-6">
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">报告正文（Markdown）</h3>
          <span class="zone-meta">可直接修改</span>
          <div class="flex gap-2">
            <button class="kind-btn" type="button" @click="copy">复制</button>
            <button class="kind-btn" type="button" @click="exportMd">导出 .md</button>
          </div>
        </header>
        <textarea
          v-model="markdown"
          class="field-input mt-4 w-full font-mono"
          rows="20"
          placeholder="点「生成报告」后在此编辑……"
        ></textarea>
        <p class="m-0 mt-3 text-xs text-[var(--text-muted)]">
          提示：重新生成会按最新任务 / 复盘重算并覆盖本页编辑；确认后请先导出。
        </p>
      </GlassCard>

      <!-- 组长批注（M4b-C §5.2）：作者视角查看；写入口仅组长（report:review(group)） -->
      <GlassCard v-if="showComments" :level="2" class="p-6">
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">组长批注</h3>
          <span class="zone-meta">{{ comments.length }} 条</span>
          <button
            v-if="canMarkReviewed"
            class="kind-btn"
            type="button"
            :disabled="flowBusy"
            @click="markReviewed"
          >
            标记已阅
          </button>
        </header>
        <div v-if="comments.length" class="mt-4 flex flex-col gap-3">
          <div v-for="c in comments" :key="c.id" class="flex gap-3">
            <span class="glow-orb h-8 w-8 text-xs font-bold">
              {{ (c.author_name || '?').slice(0, 1) }}
            </span>
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                <span class="font-semibold text-[var(--text)]">{{ c.author_name }}</span>
                <span>{{ c.created_at ? prettyDateTime(c.created_at) : '' }}</span>
              </div>
              <p class="m-0 mt-1 whitespace-pre-wrap text-sm">{{ c.body }}</p>
            </div>
          </div>
        </div>
        <p v-else class="m-0 mt-3 text-xs text-[var(--text-muted)]">
          已提交给组长，还没有批注；组长批注后会通知你。
        </p>
        <div v-if="canComment" class="mt-4 flex flex-col gap-2">
          <textarea
            v-model="commentBody"
            class="field-input w-full"
            rows="3"
            maxlength="2000"
            placeholder="写批注给作者（首条批注会自动把状态置为已阅）……"
          ></textarea>
          <div class="flex justify-end">
            <button
              class="btn-glow btn-primary btn-sm"
              type="button"
              :disabled="commentBusy || !commentBody.trim()"
              @click="postComment"
            >
              {{ commentBusy ? '发送中…' : '发送批注' }}
            </button>
          </div>
        </div>
        <p v-else-if="!isOwner" class="m-0 mt-3 text-xs text-[var(--text-muted)]">
          批注仅组长可写（BOSS / 管理员为只读视角）。
        </p>
      </GlassCard>
    </template>
  </div>
</template>