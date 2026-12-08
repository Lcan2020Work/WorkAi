<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { isQueuedError } from '@/api/client'
import { createExperience } from '@/api/experience'
import { createReview, generateReviewDraft, listReviews, updateReview } from '@/api/growth'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import {
  emptySections,
  REVIEW_SECTION_KEYS,
  REVIEW_SECTION_META,
  type Review,
  type ReviewSections,
} from '@/types/growth'
import { prettyDate, prettyDateTime, todayStr } from '@/utils/date'

/**
 * 每日复盘页（M3-B，知识库与度量 §四 / 需求 6）。
 *
 * 数据流：`GET /reviews?kind=daily&date_from=D&date_to=D` 取当天 → 无稿时空表单；
 * 「生成草稿」调 `POST /reviews/generate`（服务端聚合当天任务 / 专注时长，幂等：
 * 已有稿原样返回、不覆盖已写内容）。保存：已有 id 走 PATCH（带 base_version 乐观锁），
 * 否则 POST create（服务端只收草稿）。
 *
 * 离线纪律（与 InboxView 同款）：
 * 1. **generate 离线置灰**：命令型端点依赖服务端聚合，`opFromRequest` 刻意不认
 *    `/reviews/generate`——离线排队只会产出一条必然失败的 failed。
 * 2. **保存可离线排队**：`/reviews` 与 `/reviews/{id}` 已协议化（offline.parseReviewPath），
 *    断网由拦截器入队；**离线连续保存时合并进待发 op**（create 按 ref、update 按
 *    client_op_id），避免同周期第二条 create 撞唯一索引、旧 base_version 的 update
 *    吃假冲突。
 * 3. **本地暂存（localStorage）**：编辑 800ms 防抖落盘，保存成功即清——断网刷新 /
 *    崩溃重进页面不丢稿（缓存的读源仍是服务端，暂存只在「服务端拿不到稿」时恢复）。
 *
 * 隐私：`private` 正文仅作者可读（M-06）；页面对非作者稿件（body_visible=false）
 * 一律视为空表单——别人的复盘不可在本页编辑。
 */
const route = useRoute()
const router = useRouter()
const toast = useToastStore()
const offline = useOfflineStore()

function readDateFromQuery(): string {
  const q = route.query.date
  return typeof q === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(q) ? q : todayStr()
}

const dateStr = ref(readDateFromQuery())
const review = ref<Review | null>(null)
const sections = ref<ReviewSections>(emptySections())
const content = ref('')
const loading = ref(true)
const busy = ref(false)
const converting = ref(false)
const dirty = ref(false)

const linkOk = computed(() => offline.online && offline.backendUp !== false)
const isFinal = computed(() => review.value?.status === 'final')

/** 当前日期在 outbox 里尚未落定的 create（离线新建后又点保存 → 合并，不再造第二条）。 */
const pendingCreateRef = computed(() => {
  const op = offline.ops.find(
    (o) =>
      o.entity === 'review' &&
      o.op === 'create' &&
      (o.state === 'pending' || o.state === 'inflight') &&
      (o.payload as { period_start?: unknown } | null)?.period_start === dateStr.value,
  )
  return op?.ref_uuid ?? null
})

const pendingSync = computed(() => {
  if (pendingCreateRef.value) return true
  const id = review.value?.id
  if (!id) return false
  return offline.ops.some(
    (o) =>
      o.entity === 'review' &&
      o.entity_id === id &&
      (o.state === 'pending' || o.state === 'inflight'),
  )
})

const hasAnyContent = computed(
  () =>
    Boolean(content.value.trim()) ||
    REVIEW_SECTION_KEYS.some((k) => Boolean(sections.value[k].trim())),
)

// ── 编辑态：flush 时序（applyReview 触发的 watch 不算用户修改）─────────────
let suppressEdit = false
let draftTimer = 0

interface LocalDraft {
  sections?: Partial<ReviewSections>
  content?: string
  savedAt?: number
}

const draftKey = computed(() => `workai:review-daily:${dateStr.value}`)

function pickSections(raw: Partial<ReviewSections> | null | undefined): ReviewSections {
  const s = raw ?? {}
  return {
    done_right: s.done_right ?? '',
    improve: s.improve ?? '',
    tomorrow: s.tomorrow ?? '',
    one_line: s.one_line ?? '',
  }
}

function applyReview(row: Review) {
  suppressEdit = true
  review.value = row
  sections.value = pickSections(row.sections)
  content.value = row.content ?? ''
  dirty.value = false
  void nextTick(() => {
    suppressEdit = false
  })
}

function clearForm() {
  suppressEdit = true
  review.value = null
  sections.value = emptySections()
  content.value = ''
  dirty.value = false
  void nextTick(() => {
    suppressEdit = false
  })
}

// ── 本地暂存（离线写了不丢稿，需求 13）─────────────────────────────────
function persistLocalDraft() {
  if (!hasAnyContent.value) return
  try {
    localStorage.setItem(
      draftKey.value,
      JSON.stringify({ sections: sections.value, content: content.value, savedAt: Date.now() }),
    )
  } catch {
    /* localStorage 满 / 隐私模式：静默，服务端仍是最终真源 */
  }
}

function clearLocalDraft() {
  window.clearTimeout(draftTimer)
  draftTimer = 0
  try {
    localStorage.removeItem(draftKey.value)
  } catch {
    /* noop */
  }
}

function restoreLocalDraft(): boolean {
  try {
    const raw = localStorage.getItem(draftKey.value)
    if (!raw) return false
    const data = JSON.parse(raw) as LocalDraft
    const restored = pickSections(data.sections)
    const hasText =
      Boolean((data.content ?? '').trim()) ||
      REVIEW_SECTION_KEYS.some((k) => Boolean(restored[k].trim()))
    if (!hasText) return false
    suppressEdit = true
    sections.value = restored
    content.value = data.content ?? ''
    dirty.value = true
    void nextTick(() => {
      suppressEdit = false
    })
    toast.push('已恢复本机暂存的未保存草稿（尚未上传服务端）', 'info')
    return true
  } catch {
    return false
  }
}

watch(
  [sections, content],
  () => {
    if (suppressEdit || loading.value || isFinal.value) return
    dirty.value = true
    window.clearTimeout(draftTimer)
    draftTimer = window.setTimeout(persistLocalDraft, 800)
  },
  { deep: true },
)

// ── 加载与日期导航 ────────────────────────────────────────────────────
async function load() {
  window.clearTimeout(draftTimer)
  draftTimer = 0
  loading.value = true
  review.value = null
  try {
    const page = await listReviews({
      kind: 'daily',
      date_from: dateStr.value,
      date_to: dateStr.value,
      size: 1,
    })
    const row = page.items[0] ?? null
    // body_visible=false：别人的 private 复盘（列表事实可见、正文置空，M-06）——不可编辑
    if (row && row.body_visible) {
      applyReview(row)
      clearLocalDraft()
    } else if (!restoreLocalDraft()) {
      clearForm()
    }
  } catch {
    // 离线 / 后端掉线：不弹错；有本机暂存先恢复，否则空表单（保存仍可入队）
    if (!restoreLocalDraft()) clearForm()
  } finally {
    loading.value = false
  }
}

function shiftDay(delta: number) {
  if (dirty.value) persistLocalDraft()
  const d = new Date(`${dateStr.value}T00:00:00`)
  if (Number.isNaN(d.getTime())) return
  d.setDate(d.getDate() + delta)
  const p = (n: number) => String(n).padStart(2, '0')
  const next = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
  void router.replace({ query: { ...route.query, date: next } })
}

function goToday() {
  if (dateStr.value === todayStr()) return
  if (dirty.value) persistLocalDraft()
  void router.replace({ query: { ...route.query, date: todayStr() } })
}

onMounted(() => {
  void load()
})

watch(
  () => route.query.date,
  () => {
    const next = readDateFromQuery()
    if (next === dateStr.value) return
    dateStr.value = next
    void load()
  },
)

onBeforeUnmount(() => {
  window.clearTimeout(draftTimer)
})

// ── 生成草稿（命令型，离线置灰）─────────────────────────────────────────
async function generate() {
  if (!linkOk.value || busy.value) return
  const userDraft = { ...sections.value }
  const userContent = content.value
  busy.value = true
  try {
    const row = await generateReviewDraft(
      'daily',
      dateStr.value,
      `gen-${dateStr.value}-${Date.now()}`,
    )
    if (row) {
      applyReview(row)
      // 生成只补骨架、不覆盖用户已写内容：非空栏沿用本地
      for (const key of REVIEW_SECTION_KEYS) {
        if (userDraft[key].trim()) sections.value[key] = userDraft[key]
      }
      if (userContent.trim()) content.value = userContent
      dirty.value = hasAnyContent.value
      clearLocalDraft()
      toast.push('已按当天任务与专注生成草稿骨架', 'info')
    }
  } catch (err) {
    toast.pushError(err, '生成草稿失败')
  } finally {
    busy.value = false
  }
}

// ── 成稿拼装 ──────────────────────────────────────────────────────────
function composeContent(): string {
  const lines: string[] = [`# ${prettyDate(dateStr.value)} 复盘`, '']
  for (const meta of REVIEW_SECTION_META) {
    const text = sections.value[meta.key].trim()
    if (text) lines.push(`## ${meta.label}`, '', text, '')
  }
  return lines.join('\n').trim()
}

function fillFromSections() {
  if (isFinal.value) return
  content.value = composeContent()
  if (content.value) toast.push('已按四栏生成成稿，可继续编辑', 'info')
}

// ── 保存 / 定稿（离线合并进待发 op）────────────────────────────────────
function pendingUpdateOp() {
  const id = review.value?.id
  if (!id) return null
  return (
    offline.ops.find(
      (o) =>
        o.entity === 'review' &&
        o.op === 'update' &&
        o.entity_id === id &&
        (o.state === 'pending' || o.state === 'inflight'),
    ) ?? null
  )
}

async function save(opts: { final?: boolean } = {}) {
  if (busy.value || isFinal.value) return
  const final = Boolean(opts.final)
  if (final && !review.value) {
    // create 只能以草稿落库（REVIEW_STATUS_INVALID）：离线新建未落定时不给定稿
    toast.push('首次保存需联网落定后才能定稿', 'warning')
    return
  }
  if (final && !content.value.trim()) {
    // 定稿要求成稿非空（REVIEW_CONTENT_REQUIRED）：先按四栏自动拼装，四栏也空则拦住
    if (!hasAnyContent.value) {
      toast.push('定稿前先写点内容：成稿或四栏至少填一栏', 'warning')
      return
    }
    content.value = composeContent()
  }
  if (!review.value && !hasAnyContent.value) {
    toast.push('还没有可保存的内容', 'warning')
    return
  }

  const payloadSections = pickSections(sections.value)
  busy.value = true
  try {
    // 在线保存前先确认服务端是否已有当天稿：离线新建可能已由 outbox 补传成功，
    // 本页还没拿到 id——直接 create 会撞同周期唯一索引（uq_review_owner_kind_period）
    if (!review.value && linkOk.value) {
      const page = await listReviews({
        kind: 'daily',
        date_from: dateStr.value,
        date_to: dateStr.value,
        size: 1,
      })
      const existing = page.items[0]
      if (existing && existing.body_visible) {
        const keepSections = pickSections(sections.value)
        const keepContent = content.value
        applyReview(existing)
        sections.value = keepSections
        content.value = keepContent
        dirty.value = true
      }
    }
    if (review.value) {
      const pending = pendingUpdateOp()
      if (pending) {
        // 离线连续保存：合并进已排队的 update，只保留一次应用（避免旧 base_version 假冲突）
        await offline.mergeOpPayload(pending.client_op_id, {
          sections: payloadSections,
          content: content.value,
          ...(final ? { status: 'final' } : {}),
        })
        clearLocalDraft()
        dirty.value = false
        toast.push('已合并进本地待同步草稿（联网后自动补传）', 'info')
        return
      }
      const row = await updateReview(
        review.value.id,
        {
          sections: payloadSections,
          content: content.value,
          ...(final ? { status: 'final' as const } : {}),
          base_version: review.value.version,
        },
        `review-${review.value.id}-${Date.now()}`,
      )
      if (row) applyReview(row)
      clearLocalDraft()
      toast.push(final ? '已定稿：之后不可回退草稿（D-27）' : '已保存', 'info')
      return
    }

    const ref = pendingCreateRef.value
    if (ref) {
      // 离线新建未落定：合并进待发 create（同周期只能有一条，唯一索引口径）
      await offline.mergeIntoCreateOp(ref, {
        sections: payloadSections,
        content: content.value || null,
      })
      clearLocalDraft()
      dirty.value = false
      toast.push('已更新本地待同步草稿（联网后自动补传）', 'info')
      return
    }

    const row = await createReview(
      {
        kind: 'daily',
        period_start: dateStr.value,
        period_end: dateStr.value,
        sections: payloadSections,
        content: content.value || null,
        visibility: 'private',
        status: 'draft',
      },
      `review-new-${dateStr.value}-${Date.now()}`,
    )
    if (row) applyReview(row)
    clearLocalDraft()
    dirty.value = false
    toast.push('草稿已保存', 'info')
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已入队（create 或 update 协议化）：内容已在 outbox，清本地暂存防两份真源
      clearLocalDraft()
      dirty.value = false
      toast.push('离线：已存入本地队列，联网后自动补传', 'info')
    } else {
      toast.pushError(err, final ? '定稿失败' : '保存失败')
    }
  } finally {
    busy.value = false
  }
}

// ── 一键转素材（M3-E）：成稿/四栏摘录 + 来源回链 ─────────────────────────
async function toExperience() {
  const row = review.value
  if (!row || busy.value || converting.value) return
  const body = content.value.trim() || composeContent()
  if (!body) {
    toast.push('先写点内容（成稿或四栏）再转素材', 'warning')
    return
  }
  converting.value = true
  try {
    await createExperience(
      {
        kind: 'case',
        title: `${prettyDate(dateStr.value)} 复盘`,
        body,
        tags: null,
        source: 'review',
        source_ref: `review:${row.id}`,
      },
      `exp-from-review-${row.id}-${Date.now()}`,
    )
    toast.push('已存为经验素材（案例），可到素材库补充标签与类型说明', 'success')
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '转存素材失败')
  } finally {
    converting.value = false
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <!-- 日期与状态 -->
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <div class="flex items-center gap-2">
          <button class="kind-btn" type="button" title="前一天" @click="shiftDay(-1)">
            ‹ 前一天
          </button>
          <span class="text-base font-semibold">{{ prettyDate(dateStr) }}</span>
          <button class="kind-btn" type="button" title="后一天" @click="shiftDay(1)">
            后一天 ›
          </button>
        </div>
        <button v-if="dateStr !== todayStr()" class="kind-btn" type="button" @click="goToday">
          回到今天
        </button>
        <span
          class="status-badge tone-slate"
          title="private：正文仅本人可读；组长等角色只能看到周期与是否定稿（SECURITY §三 / M-06）"
        >
          私密 · 仅自己可见
        </span>
        <span :class="['status-badge', isFinal ? 'tone-emerald' : 'tone-amber']">
          {{ isFinal ? '已定稿' : '草稿' }}
        </span>
        <span v-if="pendingSync" class="chip due-chip" title="在离线队列中，联网后自动补传">
          待同步
        </span>
        <span class="ml-auto text-xs text-[var(--text-muted)]">
          {{ review?.updated_at ? `更新于 ${prettyDateTime(review.updated_at)}` : '' }}
        </span>
      </div>
      <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
        隐私分级 private：非作者角色不可见正文（事实可见：周期 / 状态），权限由 M-06 用例锁定。
      </p>
    </GlassCard>

    <GlassCard v-if="loading" :level="2" class="p-6">
      <div class="flex flex-col gap-3">
        <Skeleton height="24px" />
        <Skeleton height="120px" />
        <Skeleton height="120px" />
      </div>
    </GlassCard>

    <template v-else>
      <!-- 四栏 -->
      <GlassCard :level="2" class="p-6">
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">四栏复盘</h3>
          <span class="zone-meta">{{ isFinal ? '已定稿，只读' : dirty ? '有未保存修改' : '' }}</span>
          <button
            v-if="!review"
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="!linkOk || busy"
            :title="
              linkOk
                ? '按当天完成任务 / 专注时长自动填充骨架（已有稿不会覆盖已写内容）'
                : '生成草稿需联网（服务端聚合当天数据，不进离线协议）'
            "
            @click="generate"
          >
            {{ busy ? '生成中…' : '生成草稿' }}
          </button>
        </header>

        <div v-if="!review && !hasAnyContent" class="empty-state">
          <p class="m-0">这一天还没有复盘</p>
          <p class="m-0 text-xs">
            点右上「生成草稿」自动聚合当天任务与专注时长，或直接在下面写四栏。
          </p>
        </div>

        <div class="mt-4 grid gap-4 md:grid-cols-2">
          <div v-for="meta in REVIEW_SECTION_META" :key="meta.key">
            <label class="field-label" :for="`rv-${meta.key}`">{{ meta.label }}</label>
            <textarea
              :id="`rv-${meta.key}`"
              v-model="sections[meta.key]"
              class="field-input w-full"
              :rows="meta.key === 'one_line' ? 2 : 4"
              :disabled="isFinal"
              :placeholder="meta.placeholder"
            ></textarea>
          </div>
        </div>

        <p v-if="!linkOk" class="m-0 mt-3 text-xs text-[var(--warning)]">
          当前离线：生成草稿需联网（服务端聚合，不进离线协议）；编辑与保存仍可排队补传。
        </p>
      </GlassCard>

      <!-- 成稿 -->
      <GlassCard :level="2" class="p-6">
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">成稿（Markdown）</h3>
          <span class="zone-meta">定稿要求成稿非空</span>
          <button class="kind-btn" type="button" :disabled="isFinal" @click="fillFromSections">
            按四栏生成成稿
          </button>
        </header>
        <textarea
          v-model="content"
          class="field-input mt-4 w-full font-mono"
          rows="8"
          :disabled="isFinal"
          placeholder="# 今天的复盘……
（可点上方按钮按四栏自动拼装，也可手写）」"
        ></textarea>
      </GlassCard>

      <!-- 操作 -->
      <div class="flex flex-wrap items-center gap-3">
        <button
          class="btn-glow btn-primary"
          type="button"
          :disabled="busy || isFinal || (!review && !hasAnyContent)"
          @click="save()"
        >
          {{ busy ? '保存中…' : review ? '保存草稿' : '保存为今日草稿' }}
        </button>
        <button
          class="btn-glow btn-sm"
          type="button"
          :disabled="busy || isFinal || !review"
          :title="review ? '定稿后不可回退草稿（D-27）' : '首次保存需联网落定后才能定稿'"
          @click="save({ final: true })"
        >
          定稿
        </button>
        <button
          class="kind-btn"
          type="button"
          :disabled="busy || converting || !review || !hasAnyContent"
          :title="review ? '把成稿（空则按四栏拼装）存进经验素材库（案例），来源回链本条复盘' : '先保存复盘，再转素材'"
          @click="toExperience"
        >
          {{ converting ? '转存中…' : '存为经验素材' }}
        </button>
        <span v-if="isFinal" class="text-xs text-[var(--text-muted)]">
          已定稿（D-27：单向，不回退草稿）。周报 / 月报聚合在 M3-C 接入。
        </span>
        <span v-else-if="!review && hasAnyContent" class="text-xs text-[var(--text-muted)]">
          还没有服务端稿件：保存时自动创建当日草稿（private）。
        </span>
      </div>
    </template>
  </div>
</template>