<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { isQueuedError } from '@/api/client'
import { createExperience } from '@/api/experience'
import {
  createMaterial,
  deleteMaterial,
  listMaterials,
  updateMaterial,
} from '@/api/info'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useInfoCacheStore } from '@/stores/infoCache'
import { useToastStore } from '@/stores/toast'
import {
  MATERIAL_KIND_LABELS,
  MATERIAL_STATUS_LABELS,
  type Material,
  type MaterialKind,
  type MaterialStatus,
} from '@/types/info'
import { prettyDateTime } from '@/utils/date'
import { fadeEnter, fadeLeave } from '@/utils/motion'
import { inputToTags, normalizeTags } from '@/utils/tags'

/**
 * 资料库页（M2-B，信息管理 §七 `/materials`）。
 *
 * - `kind` 创建后不可改（D-22 服务端 422）：换类型 = 新建 + 归档旧行，界面上不提供
 *   「改类型」入口，避免引导用户点出必然失败的动作。
 * - 文件类只登记 `file_root_id + rel_path` 元数据；「定位」按钮依赖 Local Bridge
 *   （M2-C），现在恒置灰并标「桌面端可用」——字段存在 ≠ 功能可用。
 * - 全文抽取 / 预览属 P1（M2 明确不做，信息管理 §十）。
 *
 * M2-B 缓存：读源是 `infoCache`（computed），load() 只负责「拉页入缓存」；
 * 离线时拉取失败不弹错、不清屏，离线新建/归档/删除走后台排队（乐观行带「待同步」）。
 */
const toast = useToastStore()
const info = useInfoCacheStore()

type KindScope = 'all' | MaterialKind
const kindScope = ref<KindScope>('all')
const kindOptions: { value: KindScope; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'link', label: '链接' },
  { value: 'file', label: '文件' },
  { value: 'note', label: '笔记' },
]

const statusScope = ref<'all' | MaterialStatus>('all')
const statusOptions: { value: 'all' | MaterialStatus; label: string }[] = [
  { value: 'all', label: '全部状态' },
  { value: 'inbox', label: '收件箱' },
  { value: 'active', label: '在用' },
  { value: 'archived', label: '已归档' },
]

const rows = computed(() =>
  info.queryMaterials({
    kind: kindScope.value === 'all' ? undefined : kindScope.value,
    status: statusScope.value === 'all' ? undefined : statusScope.value,
  }),
)
/** 在线时用服务端 meta.total（权威）；离线/失败时回落为缓存行数。 */
const onlineTotal = ref<number | null>(null)
const total = computed(() => onlineTotal.value ?? rows.value.length)
const loading = ref(true)
const saving = ref(false)
const actionId = ref<number | null>(null)
const convertingId = ref<number | null>(null)

/** 新建表单：kind 固定后不可改（D-22），所以 kind 只在创建时选择。 */
const showForm = ref(false)
const form = ref({
  kind: 'link' as MaterialKind,
  title: '',
  url: '',
  rel_path: '',
  body: '',
  tags: '',
})

const formValid = computed(() => {
  if (!form.value.title.trim()) return false
  if (form.value.kind === 'link') return Boolean(form.value.url.trim())
  if (form.value.kind === 'file') return Boolean(form.value.rel_path.trim())
  return Boolean(form.value.body.trim())
})

async function load() {
  loading.value = true
  await info.hydrate()
  try {
    const page = await listMaterials({
      kind: kindScope.value === 'all' ? undefined : kindScope.value,
      status: statusScope.value === 'all' ? undefined : statusScope.value,
      size: 100,
    })
    await info.mirror('material', page.items)
    onlineTotal.value = page.total
  } catch (err) {
    // 离线/后端掉线：不弹错、不清屏——读数回落为缓存行数
    if (navigator.onLine) toast.pushError(err, '资料库加载失败')
    onlineTotal.value = null
  } finally {
    loading.value = false
  }
}

onMounted(load)

function onFilterChange() {
  void load()
}

function resetForm() {
  form.value = { kind: 'link', title: '', url: '', rel_path: '', body: '', tags: '' }
}

async function submit() {
  if (!formValid.value || saving.value) return
  saving.value = true
  try {
    await createMaterial({
      kind: form.value.kind,
      title: form.value.title.trim(),
      url: form.value.kind === 'link' ? form.value.url.trim() : null,
      rel_path: form.value.kind === 'file' ? form.value.rel_path.trim() : null,
      body: form.value.kind === 'note' ? form.value.body : null,
      tags: inputToTags(form.value.tags),
    })
    toast.push('已入库', 'info')
    showForm.value = false
    resetForm()
    await load()
  } catch (err) {
    if (isQueuedError(err)) {
      showForm.value = false
      resetForm()
      await load()
    } else {
      toast.pushError(err, '入库失败')
    }
  } finally {
    saving.value = false
  }
}

async function setStatus(row: Material, status: MaterialStatus) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await updateMaterial(
      row.id,
      { status, base_version: row.version },
      `material-status-${row.id}-${status}-${Date.now()}`,
    )
    await load()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '状态更新失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

async function remove(row: Material) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await deleteMaterial(row.id, `material-del-${row.id}-${Date.now()}`)
    toast.push('已删除', 'info')
    await load()
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '删除失败')
    else await load()
  } finally {
    actionId.value = null
  }
}

function statusTone(status: MaterialStatus): string {
  return status === 'active' ? 'success' : status === 'inbox' ? 'warning' : 'neutral'
}

// ── 一键转素材（M3-E）：三类字段互斥，转存正文按 kind 取对应列 ──────────────
function materialBody(row: Material): string {
  if (row.kind === 'note') return row.body ?? ''
  if (row.kind === 'link') return row.url ?? ''
  return row.rel_path ?? ''
}

async function toExperience(row: Material) {
  if (convertingId.value !== null) return
  convertingId.value = row.id
  try {
    await createExperience(
      {
        kind: 'case',
        title: row.title,
        body: materialBody(row),
        tags: normalizeTags(row.tags),
        source: 'material',
        source_ref: `material:${row.id}`,
      },
      `exp-from-material-${row.id}-${Date.now()}`,
    )
    toast.push('已存为经验素材（案例），可在素材库补充归类与标签', 'success')
  } catch (err) {
    if (!isQueuedError(err)) toast.pushError(err, '转存素材失败')
  } finally {
    convertingId.value = null
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-center gap-3">
        <Segmented v-model="kindScope" :options="kindOptions" @update:model-value="onFilterChange" />
        <Segmented
          v-model="statusScope"
          :options="statusOptions"
          @update:model-value="onFilterChange"
        />
        <p class="m-0 text-xs text-[var(--text-muted)]">
          共 {{ total }} 条 · 三类字段互斥（链接 url / 文件路径 / 笔记正文），kind 创建后不可改（D-22）
        </p>
        <button
          class="btn-glow btn-primary btn-sm ml-auto"
          type="button"
          @click="showForm = !showForm"
        >
          {{ showForm ? '收起' : '新建资料' }}
        </button>
      </div>

      <form v-if="showForm" class="mt-4 flex flex-col gap-3" @submit.prevent="submit">
        <div class="flex flex-wrap items-end gap-3">
          <div>
            <span class="field-label">类型（不可改）</span>
            <Segmented
              v-model="form.kind"
              :options="[
                { value: 'link', label: '链接' },
                { value: 'file', label: '文件' },
                { value: 'note', label: '笔记' },
              ]"
            />
          </div>
          <div class="min-w-48 flex-1">
            <label class="field-label" for="material-title">标题</label>
            <input
              id="material-title"
              v-model="form.title"
              class="field-input w-full"
              maxlength="300"
              placeholder="这份资料是什么"
            />
          </div>
          <div class="min-w-48 flex-1">
            <label class="field-label" for="material-tags">标签</label>
            <input
              id="material-tags"
              v-model="form.tags"
              class="field-input w-full"
              maxlength="200"
              placeholder="逗号分隔（可选）"
            />
          </div>
        </div>
        <div v-if="form.kind === 'link'">
          <label class="field-label" for="material-url">链接</label>
          <input
            id="material-url"
            v-model="form.url"
            class="field-input w-full"
            maxlength="1000"
            placeholder="https://…"
          />
        </div>
        <div v-else-if="form.kind === 'file'">
          <label class="field-label" for="material-path">相对路径</label>
          <input
            id="material-path"
            v-model="form.rel_path"
            class="field-input w-full"
            maxlength="1000"
            placeholder="docs/report.pdf（文件根目录属 M2-C 桥批次）"
          />
        </div>
        <div v-else>
          <label class="field-label" for="material-body">正文</label>
          <textarea
            id="material-body"
            v-model="form.body"
            class="field-input w-full"
            rows="4"
            placeholder="笔记内容……"
          ></textarea>
        </div>
        <div class="flex items-center gap-2">
          <button
            class="btn-glow btn-primary btn-sm"
            type="submit"
            :disabled="!formValid || saving"
          >
            {{ saving ? '保存中…' : '保存' }}
          </button>
          <span v-if="!formValid" class="text-xs text-[var(--text-muted)]">
            {{ form.kind === 'link' ? '链接类需要标题 + URL' : form.kind === 'file' ? '文件类需要标题 + 相对路径' : '笔记类需要标题 + 正文' }}
          </span>
        </div>
      </form>
    </GlassCard>

    <GlassCard :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">资料库</h3>
        <span class="zone-meta">{{ rows.length }} / {{ total }} 条</span>
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="56px" />
        <Skeleton height="56px" />
      </div>
      <div v-else-if="!rows.length" class="empty-state">
        <p class="m-0">还没有资料——先新建一条链接、文件或笔记</p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="rows.length" key="list" class="flex flex-col gap-2">
          <div
            v-for="(row, i) in rows"
            :key="row.id"
            class="outcome-row stagger-in"
            :style="{ '--i': Math.min(i, 8) }"
          >
            <div class="outcome-main">
              <span class="chip">{{ MATERIAL_KIND_LABELS[row.kind] }}</span>
              <span :class="['status-badge', `tone-${statusTone(row.status)}`]">
                {{ MATERIAL_STATUS_LABELS[row.status] }}
              </span>
              <a
                v-if="row.kind === 'link' && row.url"
                class="outcome-title"
                :href="row.url"
                target="_blank"
                rel="noopener noreferrer"
                :title="row.title"
              >{{ row.title }}</a>
              <span v-else class="outcome-title" :title="row.title">{{ row.title }}</span>
              <span v-for="tag in normalizeTags(row.tags)" :key="tag" class="chip due-chip">{{ tag }}</span>
              <span v-if="info.isPending(row)" class="chip due-chip" title="在离线队列中，联网后自动补传">待同步</span>
              <span v-if="row.rel_path" class="text-xs text-[var(--text-muted)]">{{ row.rel_path }}</span>
              <span class="ml-auto text-xs text-[var(--text-muted)]">
                {{ row.created_at ? prettyDateTime(row.created_at) : '—' }}
              </span>
            </div>
            <div class="flex shrink-0 gap-2">
              <button
                class="kind-btn"
                type="button"
                :disabled="convertingId === row.id"
                title="把这条资料存进经验素材库（案例），来源回链本条资料"
                @click="toExperience(row)"
              >
                {{ convertingId === row.id ? '转存中…' : '存为素材' }}
              </button>
              <button
                v-if="row.kind === 'file'"
                class="kind-btn"
                type="button"
                disabled
                title="文件定位依赖 Local Bridge，M2-C 提供（桌面端可用）"
              >
                定位
              </button>
              <button
                v-if="row.status !== 'active'"
                class="kind-btn on"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'active')"
              >
                置为在用
              </button>
              <button
                v-if="row.status !== 'archived'"
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                @click="setStatus(row, 'archived')"
              >
                归档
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