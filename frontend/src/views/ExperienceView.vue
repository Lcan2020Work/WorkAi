<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { isQueuedError } from '@/api/client'
import {
  createExperience,
  deleteExperience,
  getExperience,
  listExperience,
  searchExperienceFts,
  updateExperience,
  type ExperienceHit,
} from '@/api/experience'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import {
  EXPERIENCE_KIND_LABELS,
  EXPERIENCE_KIND_META,
  EXPERIENCE_SOURCE_LABELS,
  type Experience,
  type ExperienceKind,
  type ExperienceStatus,
} from '@/types/experience'
import { prettyDateTime } from '@/utils/date'
import { fadeEnter, fadeLeave } from '@/utils/motion'
import { inputToTags, normalizeTags, tagsToInput } from '@/utils/tags'

/**
 * 经验素材库页（M3-E，知识库与度量 §三.5 / 需求 7 `/experience`）。
 *
 * 三块能力与对应纪律：
 * 1. **五类 + 标签**：kind 创建后不可改（D-22）——编辑态只读展示类型，换类 =
 *    新建 + 归档旧行；tags 为字符串数组（TD-36 起与任务域并轨，输入框仍是逗号串）。
 * 2. **FTS 检索**：搜索框非空时切到 `/search?types=experience`（FTS5，带片段与
 *    排序）；索引是服务端派生数据（D-20），离线不可搜——输入框置灰并标注，
 *    不排队注定过期的查询。清空搜索回到列表模式。
 * 3. **离线入队**（与知识库 documents 刻意不同）：`/experience` 已协议化
 *    （offline.parseExperiencePath），新建 / 编辑 / 归档 / 删除断网自动入队、
 *    联网后由 `_dispatch_experience` 补传；页头显示「待同步 N」。
 *
 * 转存入口在来源页：复盘页「存为经验素材」、资料行「存为素材」，写
 * `source='review'|'material'` + `source_ref='review:{id}'|'material:{id}'` 回链；
 * 本页只负责消费与展示来源 chip。
 */
const toast = useToastStore()
const offline = useOfflineStore()

const linkOk = computed(() => offline.online && offline.backendUp !== false)

function errCode(err: unknown): string | undefined {
  return (err as { response?: { data?: { error?: { code?: string } } } } | null)?.response?.data
    ?.error?.code
}

// ── 筛选与列表 ─────────────────────────────────────────────────────────
type KindScope = 'all' | ExperienceKind
const kindScope = ref<KindScope>('all')
const kindOptions: { value: KindScope; label: string }[] = [
  { value: 'all', label: '全部' },
  ...EXPERIENCE_KIND_META.map((m) => ({ value: m.key as KindScope, label: m.label })),
]

const statusScope = ref<'all' | ExperienceStatus>('all')
const statusOptions: { value: 'all' | ExperienceStatus; label: string }[] = [
  { value: 'all', label: '全部状态' },
  { value: 'active', label: '在用' },
  { value: 'archived', label: '已归档' },
]

const rows = ref<Experience[]>([])
const total = ref(0)
const loading = ref(true)
const actionId = ref<number | null>(null)

/** 本机 outbox 中该实体的待传条数（离线新建/编辑后给用户一个明确读数）。 */
const pendingCount = computed(
  () =>
    offline.ops.filter(
      (o) =>
        o.entity === 'experience' && (o.state === 'pending' || o.state === 'inflight'),
    ).length,
)

async function load() {
  loading.value = true
  try {
    const page = await listExperience({
      kind: kindScope.value === 'all' ? undefined : kindScope.value,
      status: statusScope.value === 'all' ? undefined : statusScope.value,
      size: 100,
    })
    rows.value = page.items
    total.value = page.total
  } catch (err) {
    // 离线 / 后端掉线：不弹错、不清屏——读源在服务端，页面顶部已如实提示不可浏览
    if (navigator.onLine) toast.pushError(err, '素材库加载失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)

function onFilterChange() {
  void load()
}

// ── FTS 检索（在线；清空回到列表）──────────────────────────────────────
const q = ref('')
const hits = ref<ExperienceHit[] | null>(null)
const searching = ref(false)
let searchTimer = 0

async function runSearch(term: string) {
  try {
    const items = await searchExperienceFts(term)
    // 往返期间用户又改了关键字：丢弃过期结果
    if (q.value.trim() !== term) return
    hits.value = items
  } catch (err) {
    if (q.value.trim() !== term) return
    toast.pushError(err, '检索失败')
    hits.value = []
  } finally {
    if (q.value.trim() === term) searching.value = false
  }
}

watch(q, () => {
  window.clearTimeout(searchTimer)
  const term = q.value.trim()
  if (!term) {
    hits.value = null
    searching.value = false
    return
  }
  if (!linkOk.value) {
    // 离线：FTS 索引在服务端，不搜也不排队（与全局搜索同纪律）
    hits.value = null
    searching.value = false
    return
  }
  searching.value = true
  searchTimer = window.setTimeout(() => void runSearch(term), 350)
})

async function openHit(hit: ExperienceHit) {
  if (!linkOk.value) return
  try {
    const row = await getExperience(hit.id)
    if (row) openEdit(row)
  } catch (err) {
    toast.pushError(err, '打开素材失败')
  }
}

// ── 新建 / 编辑 ────────────────────────────────────────────────────────
type FormMode = 'create' | 'edit' | null
const formMode = ref<FormMode>(null)
const editing = ref<Experience | null>(null)
const saving = ref(false)
const form = ref({
  kind: 'pitfall' as ExperienceKind,
  title: '',
  body: '',
  tags: '',
})

const formValid = computed(() => Boolean(form.value.title.trim()))

function resetForm() {
  form.value = { kind: 'pitfall', title: '', body: '', tags: '' }
}

function openCreate() {
  formMode.value = 'create'
  editing.value = null
  resetForm()
}

function openEdit(row: Experience) {
  formMode.value = 'edit'
  editing.value = row
  form.value = {
    kind: row.kind,
    title: row.title,
    body: row.body ?? '',
    tags: tagsToInput(row.tags),
  }
}

function cancelForm() {
  formMode.value = null
  editing.value = null
  resetForm()
}

async function submit() {
  if (!formValid.value || saving.value) return
  saving.value = true
  const title = form.value.title.trim()
  const body = form.value.body
  const tags = inputToTags(form.value.tags)
  try {
    if (formMode.value === 'edit' && editing.value) {
      const row = await updateExperience(
        editing.value.id,
        { title, body, tags, base_version: editing.value.version },
        `exp-${editing.value.id}-${Date.now()}`,
      )
      if (row) openEdit(row)
      toast.push('已保存（标题 / 正文 / 标签变更）', 'info')
      await load()
    } else {
      await createExperience(
        { kind: form.value.kind, title, body, tags, source: 'manual' },
        `exp-new-${Date.now()}`,
      )
      toast.push('已存为经验素材', 'success')
      cancelForm()
      await load()
    }
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已入队（create/update 协议化）：内容已在 outbox，关表单防两份真源
      cancelForm()
      await load()
    } else if (errCode(err) === 'EXPERIENCE_VERSION_CONFLICT') {
      // 409：自动拉最新，避免用户在旧版上反复重试
      const fresh = editing.value ? await getExperience(editing.value.id).catch(() => null) : null
      if (fresh) openEdit(fresh)
      toast.push('该素材已被其它端修改：已拉取最新版本，请重新编辑', 'danger')
    } else {
      toast.pushError(err, formMode.value === 'edit' ? '保存失败' : '新建失败')
    }
  } finally {
    saving.value = false
  }
}

// ── 状态 / 删除 ────────────────────────────────────────────────────────
async function setStatus(row: Experience, status: ExperienceStatus) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await updateExperience(
      row.id,
      { status, base_version: row.version },
      `exp-status-${row.id}-${status}-${Date.now()}`,
    )
    if (editing.value?.id === row.id) {
      const fresh = await getExperience(row.id).catch(() => null)
      if (fresh) openEdit(fresh)
    }
    await load()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '状态更新失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

async function remove(row: Experience) {
  if (actionId.value !== null) return
  if (!window.confirm(`删除素材「${row.title || '未命名'}」？删除后不可恢复。`)) return
  actionId.value = row.id
  try {
    await deleteExperience(row.id, `exp-del-${row.id}-${Date.now()}`)
    if (editing.value?.id === row.id) cancelForm()
    toast.push('已删除', 'info')
    await load()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

function statusTone(status: ExperienceStatus): string {
  return status === 'active' ? 'success' : 'neutral'
}

function kindTone(kind: ExperienceKind): string {
  return EXPERIENCE_KIND_META.find((m) => m.key === kind)?.tone ?? 'slate'
}

function sourceLabel(row: Experience): string {
  return EXPERIENCE_SOURCE_LABELS[row.source] ?? row.source
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <p v-if="!linkOk" class="m-0 text-xs text-[var(--warning)]">
      当前离线：新建 / 编辑 / 归档 / 删除会自动进入本地队列，联网后补传；全文检索需联网
      （FTS 索引在服务端），列表暂不可刷新。
    </p>

    <!-- 筛选 + 检索 + 新建 -->
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <Segmented v-model="kindScope" :options="kindOptions" @update:model-value="onFilterChange" />
        <Segmented
          v-model="statusScope"
          :options="statusOptions"
          @update:model-value="onFilterChange"
        />
        <span v-if="pendingCount" class="chip due-chip" title="在离线队列中，联网后自动补传">
          待同步 {{ pendingCount }}
        </span>
        <button class="btn-glow btn-primary btn-sm ml-auto" type="button" @click="openCreate">
          + 新建素材
        </button>
      </div>
      <div class="mt-3 flex flex-wrap items-center gap-3">
        <input
          v-model="q"
          class="field-input w-full max-w-md"
          :disabled="!linkOk"
          :placeholder="linkOk ? '全文检索：标题 / 正文 / 标签…' : '离线不可检索（FTS 在服务端）'"
          :title="linkOk ? 'FTS5 全文检索（/search?types=experience）' : '索引是服务端派生数据（D-20），离线不搜'"
          aria-label="检索经验素材"
        />
        <span v-if="searching" class="text-xs text-[var(--text-muted)]">检索中…</span>
        <span v-else-if="hits" class="text-xs text-[var(--text-muted)]">
          命中 {{ hits.length }} 条 · 清空关键字回到列表
        </span>
        <span v-else class="text-xs text-[var(--text-muted)]">
          共 {{ total }} 条 · 五类：踩坑 / 技巧 / 话术 / 模板 / 案例（类型创建后不可改，D-22）
        </span>
      </div>
    </GlassCard>

    <!-- 新建 / 编辑表单 -->
    <GlassCard v-if="formMode" :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">
          {{ formMode === 'edit' ? `编辑素材 #${editing?.id}` : '新建素材' }}
        </h3>
        <span v-if="formMode === 'edit'" class="zone-meta">
          v{{ editing?.version }} · 来源「{{ editing ? sourceLabel(editing) : '' }}」
        </span>
        <button class="kind-btn ml-auto" type="button" @click="cancelForm">取消</button>
      </header>
      <form class="mt-4 flex flex-col gap-4" @submit.prevent="submit">
        <div class="grid gap-4 sm:grid-cols-2">
          <div>
            <label class="field-label" for="exp-kind">类型（创建后不可改）</label>
            <select
              id="exp-kind"
              v-model="form.kind"
              class="field-input w-full"
              :disabled="formMode === 'edit'"
            >
              <option v-for="meta in EXPERIENCE_KIND_META" :key="meta.key" :value="meta.key">
                {{ meta.label }} —— {{ meta.hint }}
              </option>
            </select>
          </div>
          <div>
            <label class="field-label" for="exp-title">标题</label>
            <input
              id="exp-title"
              v-model="form.title"
              class="field-input w-full"
              maxlength="300"
              placeholder="一句话说清这条经验是什么"
            />
          </div>
        </div>
        <div>
          <label class="field-label" for="exp-body">正文（可空；记得写「下次怎么做」）</label>
          <textarea
            id="exp-body"
            v-model="form.body"
            class="field-input w-full"
            rows="6"
            placeholder="背景 / 经过 / 结论 / 下次照做的动作……"
          ></textarea>
        </div>
        <div>
          <label class="field-label" for="exp-tags">标签（逗号分隔，可选）</label>
          <input
            id="exp-tags"
            v-model="form.tags"
            class="field-input w-full"
            maxlength="200"
            placeholder="如：沟通,复盘,数据处理"
          />
        </div>
        <div class="flex items-center gap-2">
          <button class="btn-glow btn-primary btn-sm" type="submit" :disabled="!formValid || saving">
            {{ saving ? '保存中…' : formMode === 'edit' ? '保存修改' : '存为素材' }}
          </button>
          <span v-if="!formValid" class="text-xs text-[var(--text-muted)]">标题必填</span>
          <span v-else-if="!linkOk" class="text-xs text-[var(--text-muted)]">
            离线保存会进入本地队列，联网后自动补传
          </span>
        </div>
      </form>
    </GlassCard>

    <!-- 搜索结果（FTS） -->
    <GlassCard v-if="hits" :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">检索结果</h3>
        <span class="zone-meta">FTS5 · 「{{ q.trim() }}」</span>
      </header>
      <div v-if="!hits.length" class="empty-state mt-3">
        <p class="m-0">没有命中——换个关键词，或清空搜索回到列表</p>
      </div>
      <div v-else class="mt-3 flex flex-col gap-2">
        <div v-for="hit in hits" :key="hit.id" class="outcome-row">
          <div class="outcome-main">
            <span class="chip">#{{ hit.id }}</span>
            <span class="outcome-title" :title="hit.title">{{ hit.title }}</span>
            <span class="hit-snippet">{{ hit.snippet }}</span>
          </div>
          <div class="flex shrink-0 gap-2">
            <button class="kind-btn" type="button" @click="openHit(hit)">打开</button>
          </div>
        </div>
      </div>
    </GlassCard>

    <!-- 素材列表 -->
    <GlassCard v-else :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">素材库</h3>
        <span class="zone-meta">{{ rows.length }} / {{ total }} 条</span>
      </header>

      <div v-if="loading" class="mt-3 flex flex-col gap-3">
        <Skeleton height="56px" />
        <Skeleton height="56px" />
      </div>
      <div v-else-if="!rows.length" class="empty-state mt-3">
        <p class="m-0">还没有经验素材——点右上「+ 新建素材」，或从复盘 / 资料一键转存</p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="rows.length" key="list" class="mt-3 flex flex-col gap-2">
          <div
            v-for="(row, i) in rows"
            :key="row.id"
            class="outcome-row stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <div class="outcome-main">
              <span :class="['status-badge', `tone-${kindTone(row.kind)}`]">
                {{ EXPERIENCE_KIND_LABELS[row.kind] ?? row.kind }}
              </span>
              <span :class="['status-badge', `tone-${statusTone(row.status)}`]">
                {{ row.status === 'active' ? '在用' : '已归档' }}
              </span>
              <span class="outcome-title" :title="row.title">{{ row.title }}</span>
              <span v-for="tag in normalizeTags(row.tags)" :key="tag" class="chip due-chip">{{ tag }}</span>
              <span
                class="chip"
                :title="row.source_ref ? `来源回链：${row.source_ref}` : '手动创建'"
              >
                {{ sourceLabel(row) }}
              </span>
              <span class="ml-auto text-xs text-[var(--text-muted)]">
                {{ row.updated_at ? prettyDateTime(row.updated_at) : '—' }}
              </span>
            </div>
            <div class="flex shrink-0 gap-2">
              <button class="kind-btn" type="button" @click="openEdit(row)">编辑</button>
              <button
                v-if="row.status === 'active'"
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'archived')"
              >
                归档
              </button>
              <button
                v-else
                class="kind-btn on"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'active')"
              >
                恢复
              </button>
              <button
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="remove(row)"
              >
                删除
              </button>
            </div>
          </div>
        </div>
      </Transition>
    </GlassCard>
  </div>
</template>

<style scoped>
.hit-snippet {
  flex: 1 1 260px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-muted);
  font-size: 0.75rem;
}
</style>