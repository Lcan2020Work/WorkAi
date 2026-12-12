<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createDocument,
  deleteDocument,
  fetchDocumentTree,
  getDocument,
  listVersions,
  publishDocument,
  rollbackDocument,
  unpublishDocument,
  updateDocument,
} from '@/api/knowledge'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { Document, DocumentMeta, DocumentVersion } from '@/types/knowledge'
import { prettyDateTime } from '@/utils/date'
import { inputToTags, tagsToInput } from '@/utils/tags'

/**
 * 个人知识库（M3-D，知识库与度量 §三.2 / §六）。
 *
 * 结构：左侧分类树（`parent_id` 自引用，客户端按扁平列表组装）+ 右侧编辑器
 * （标题 / 标签 / 父节点 / Markdown 正文）+ 版本历史（回看 / 恢复）。
 *
 * 离线纪律（D-24）：documents **不进 sync**——所有写操作在线直连，离线一律置灰
 * 并明示「需联网」；与 reviews / captures 的「排队补传」刻意不同，避免长文 +
 * 版本快照的冲突合并成本。
 *
 * 版本语义：每次保存（标题/正文变更）落一版快照；恢复 = 旧内容写回主档再落一版，
 * 历史不可变（§3.2）。保存带 `base_version` 乐观锁，409 时自动拉取最新并提示重编。
 */
const toast = useToastStore()
const offline = useOfflineStore()

const linkOk = computed(() => offline.online && offline.backendUp !== false)

// ── 分类树 ────────────────────────────────────────────────────────────
const metas = ref<DocumentMeta[]>([])
const loadingTree = ref(true)
const filter = ref('')
const collapsedIds = ref<Set<number>>(new Set())

const childrenMap = computed(() => {
  const map = new Map<number | null, DocumentMeta[]>()
  for (const m of metas.value) {
    const key = m.parent_id ?? null
    const arr = map.get(key) ?? []
    arr.push(m)
    map.set(key, arr)
  }
  return map
})

interface TreeRow {
  meta: DocumentMeta
  depth: number
  hasChildren: boolean
}

function flattenAll(): TreeRow[] {
  const rows: TreeRow[] = []
  const walk = (parent: number | null, depth: number) => {
    for (const m of childrenMap.value.get(parent) ?? []) {
      rows.push({ meta: m, depth, hasChildren: (childrenMap.value.get(m.id) ?? []).length > 0 })
      walk(m.id, depth + 1)
    }
  }
  walk(null, 0)
  return rows
}

/** 树行（折叠生效）；过滤时退化为平铺匹配，不做层级。 */
const treeRows = computed<TreeRow[]>(() => {
  const q = filter.value.trim().toLowerCase()
  if (q) {
    return metas.value
      .filter((m) => m.title.toLowerCase().includes(q))
      .map((m) => ({ meta: m, depth: 0, hasChildren: false }))
  }
  const rows: TreeRow[] = []
  const walk = (parent: number | null, depth: number) => {
    for (const m of childrenMap.value.get(parent) ?? []) {
      const hasChildren = (childrenMap.value.get(m.id) ?? []).length > 0
      rows.push({ meta: m, depth, hasChildren })
      if (hasChildren && !collapsedIds.value.has(m.id)) walk(m.id, depth + 1)
    }
  }
  walk(null, 0)
  return rows
})

function toggleCollapse(id: number) {
  const next = new Set(collapsedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsedIds.value = next
}

// ── 编辑器 ────────────────────────────────────────────────────────────
const doc = ref<Document | null>(null)
const versions = ref<DocumentVersion[]>([])
const loadingDoc = ref(false)
const busy = ref(false)

const title = ref('')
const body = ref('')
const tags = ref('')
const parentId = ref<number | null>(null)

const dirty = computed(
  () =>
    Boolean(doc.value) &&
    (title.value !== doc.value?.title ||
      body.value !== doc.value?.body ||
      tags.value !== tagsToInput(doc.value?.tags) ||
      parentId.value !== doc.value?.parent_id),
)
const isPublished = computed(() => doc.value?.status === 'published')
const shareUrl = computed(() => (doc.value?.share_token ? `/pub/${doc.value.share_token}` : ''))
const absoluteShareUrl = computed(() =>
  shareUrl.value ? `${window.location.origin}${shareUrl.value}` : '',
)
const versionsDesc = computed(() => [...versions.value].reverse())

/** 父节点候选：排除自己与自己的后代（服务端另有环路校验，此处只做前台防呆）。 */
const parentOptions = computed(() => {
  const self = doc.value?.id
  const banned = new Set<number>()
  if (self != null) {
    banned.add(self)
    const stack = [self]
    while (stack.length) {
      const cur = stack.pop() as number
      for (const child of childrenMap.value.get(cur) ?? []) {
        banned.add(child.id)
        stack.push(child.id)
      }
    }
  }
  return flattenAll().filter((row) => !banned.has(row.meta.id))
})

function applyDoc(row: Document) {
  doc.value = row
  title.value = row.title
  body.value = row.body
  tags.value = tagsToInput(row.tags)
  parentId.value = row.parent_id
}

function clearEditor() {
  doc.value = null
  versions.value = []
  title.value = ''
  body.value = ''
  tags.value = ''
  parentId.value = null
}

async function refreshTree() {
  try {
    metas.value = await fetchDocumentTree()
  } catch (err) {
    toast.pushError(err, '分类树加载失败')
  } finally {
    loadingTree.value = false
  }
}

async function refreshVersions(id: number) {
  versions.value = await listVersions(id).catch(() => [])
}

async function selectDoc(id: number) {
  if (doc.value?.id === id) return
  if (dirty.value && !window.confirm('当前文档有未保存修改，切换将丢弃。继续？')) return
  loadingDoc.value = true
  try {
    const row = await getDocument(id)
    applyDoc(row)
    await refreshVersions(id)
  } catch (err) {
    toast.pushError(err, '文档加载失败')
  } finally {
    loadingDoc.value = false
  }
}

async function createDoc() {
  if (!linkOk.value) {
    toast.push('新建文档需联网（知识库不进离线协议，D-24）', 'info')
    return
  }
  if (dirty.value && !window.confirm('当前文档有未保存修改，新建将丢弃。继续？')) return
  busy.value = true
  try {
    const row = await createDocument({ title: '未命名文档', body: '' })
    applyDoc(row)
    await refreshVersions(row.id)
    await refreshTree()
    toast.push('已新建文档：改好标题后点保存', 'info')
  } catch (err) {
    toast.pushError(err, '新建失败')
  } finally {
    busy.value = false
  }
}

function errCode(err: unknown): string | undefined {
  return (err as { response?: { data?: { error?: { code?: string } } } } | null)?.response?.data
    ?.error?.code
}

async function save() {
  if (!doc.value || busy.value) return
  if (!linkOk.value) {
    toast.push('保存需联网（知识库不进离线协议，D-24）', 'info')
    return
  }
  const nextTitle = title.value.trim()
  if (!nextTitle) {
    toast.push('标题不能为空', 'danger')
    return
  }
  busy.value = true
  try {
    const row = await updateDocument(doc.value.id, {
      title: nextTitle,
      body: body.value,
      tags: inputToTags(tags.value),
      parent_id: parentId.value,
      base_version: doc.value.version,
    })
    applyDoc(row)
    await refreshVersions(row.id)
    await refreshTree()
    toast.push('已保存（每保存落一版快照）', 'info')
  } catch (err) {
    if (errCode(err) === 'DOCUMENT_VERSION_CONFLICT') {
      // 409：自动拉最新，避免用户在旧版上反复重试
      const fresh = await getDocument(doc.value.id).catch(() => null)
      if (fresh) {
        applyDoc(fresh)
        await refreshVersions(fresh.id)
      }
      toast.push('该文档已被其它端修改：已拉取最新版本，请重新编辑', 'danger')
    } else {
      toast.pushError(err, '保存失败')
    }
  } finally {
    busy.value = false
  }
}

async function removeDoc() {
  const row = doc.value
  if (!row || busy.value) return
  if (!linkOk.value) {
    toast.push('删除需联网（知识库不进离线协议，D-24）', 'info')
    return
  }
  if (!window.confirm(`删除文档「${row.title || '未命名'}」？版本历史一并清除。`)) return
  busy.value = true
  try {
    await deleteDocument(row.id)
    clearEditor()
    await refreshTree()
    toast.push('已删除文档', 'info')
  } catch (err) {
    toast.pushError(err, '删除失败')
  } finally {
    busy.value = false
  }
}

async function publish() {
  const row = doc.value
  if (!row || busy.value) return
  if (!linkOk.value) {
    toast.push('发布需联网（知识库不进离线协议，D-24）', 'info')
    return
  }
  busy.value = true
  try {
    const updated = await publishDocument(row.id)
    applyDoc(updated)
    await refreshTree()
    toast.push('已发布：复制分享链接发给对方即可匿名阅读', 'success')
  } catch (err) {
    toast.pushError(err, '发布失败')
  } finally {
    busy.value = false
  }
}

async function unpublish() {
  const row = doc.value
  if (!row || busy.value) return
  if (!linkOk.value) return
  if (!window.confirm('撤销发布后旧链接立即失效（已发出的链接会 404）。继续？')) return
  busy.value = true
  try {
    const updated = await unpublishDocument(row.id)
    applyDoc(updated)
    await refreshTree()
    toast.push('已撤销发布，旧链接已失效', 'info')
  } catch (err) {
    toast.pushError(err, '撤销失败')
  } finally {
    busy.value = false
  }
}

async function copyShare() {
  try {
    await navigator.clipboard.writeText(absoluteShareUrl.value)
    toast.push('分享链接已复制')
  } catch {
    toast.push('复制失败（浏览器剪贴板权限受限）', 'danger')
  }
}

// ── 版本历史 ──────────────────────────────────────────────────────────
const previewNo = ref<number | null>(null)

function togglePreview(no: number) {
  previewNo.value = previewNo.value === no ? null : no
}

function previewBody(no: number): string {
  return versions.value.find((v) => v.version_no === no)?.body ?? ''
}

async function rollback(no: number) {
  const row = doc.value
  if (!row || busy.value) return
  if (!linkOk.value) {
    toast.push('恢复版本需联网（知识库不进离线协议，D-24）', 'info')
    return
  }
  if (
    !window.confirm(
      `恢复 v${no}？当前内容会作为新版本保留（回滚 = 旧内容写回再落一版，历史不可变）。`,
    )
  )
    return
  busy.value = true
  try {
    const updated = await rollbackDocument(row.id, no)
    applyDoc(updated)
    await refreshVersions(updated.id)
    await refreshTree()
    toast.push(`已恢复到 v${no}（已落新版本 v${updated.version}）`, 'success')
  } catch (err) {
    toast.pushError(err, '恢复失败')
  } finally {
    busy.value = false
  }
}

onMounted(refreshTree)
</script>

<template>
  <div class="flex flex-col gap-6">
    <p v-if="!linkOk" class="m-0 text-xs text-[var(--warning)]">
      当前离线：知识库文档不进离线协议（D-24），新建 / 保存 / 发布 / 恢复版本均需联网；
      本地既有数据不受影响，联网后照常操作。
    </p>

    <div class="grid gap-6 lg:grid-cols-[340px_minmax(0,1fr)]">
      <!-- 分类树 -->
      <GlassCard :level="1" class="self-start p-4">
        <header class="zone-head">
          <span class="zone-tick" aria-hidden="true"></span>
          <h3 class="zone-title">分类树</h3>
          <button
            class="kind-btn"
            type="button"
            :disabled="busy || !linkOk"
            title="新建根文档；成文后可用「父节点」挂到任意分类下"
            @click="createDoc"
          >
            + 新建
          </button>
        </header>
        <input
          v-model="filter"
          class="field-input mt-3 w-full"
          placeholder="按标题过滤…"
          aria-label="按标题过滤"
        />
        <div v-if="loadingTree" class="mt-3 flex flex-col gap-2">
          <Skeleton height="20px" />
          <Skeleton height="20px" />
          <Skeleton height="20px" />
        </div>
        <div v-else-if="!treeRows.length" class="empty-state m-0 mt-3">
          <p class="m-0">还没有文档</p>
          <p class="m-0 text-xs">点右上「+ 新建」创建第一篇；父节点可随时在右侧调整。</p>
        </div>
        <div v-else class="mt-3 flex flex-col gap-0.5">
          <div
            v-for="row in treeRows"
            :key="row.meta.id"
            class="kb-node"
            :style="{ paddingLeft: `${row.depth * 14}px` }"
          >
            <button
              v-if="row.hasChildren"
              class="kb-node-toggle"
              type="button"
              :aria-label="collapsedIds.has(row.meta.id) ? '展开' : '收起'"
              @click="toggleCollapse(row.meta.id)"
            >
              {{ collapsedIds.has(row.meta.id) ? '▸' : '▾' }}
            </button>
            <span v-else class="kb-node-dot" aria-hidden="true"></span>
            <button
              type="button"
              :class="['kb-node-title', { active: doc?.id === row.meta.id }]"
              @click="selectDoc(row.meta.id)"
            >
              <span class="truncate">{{ row.meta.title || '（未命名）' }}</span>
              <span
                v-if="row.meta.status === 'published'"
                class="kb-node-pub"
                title="已发布：短链匿名可读"
                >●</span>
            </button>
          </div>
        </div>
      </GlassCard>

      <div class="flex min-w-0 flex-col gap-6">
        <GlassCard v-if="loadingDoc" :level="2" class="p-6">
          <div class="flex flex-col gap-3">
            <Skeleton height="24px" />
            <Skeleton height="220px" />
          </div>
        </GlassCard>

        <!-- 编辑器 -->
        <GlassCard v-else-if="doc" :level="2" class="p-6">
          <header class="zone-head">
            <span class="zone-tick" aria-hidden="true"></span>
            <h3 class="zone-title">文档</h3>
            <span :class="['status-badge', isPublished ? 'tone-emerald' : 'tone-slate']">
              {{ isPublished ? '已发布' : '草稿' }}
            </span>
            <span class="zone-meta">
              v{{ doc.version }}
              <template v-if="doc.updated_at"> · 更新于 {{ prettyDateTime(doc.updated_at) }}</template>
              <template v-if="dirty"> · 有未保存修改</template>
            </span>
          </header>

          <div class="mt-4 flex flex-wrap gap-3">
            <input
              v-model="title"
              class="field-input flex-1"
              style="min-width: 220px"
              placeholder="文档标题"
              aria-label="文档标题"
            />
            <input
              v-model="tags"
              class="field-input"
              style="width: 200px"
              placeholder="标签（逗号分隔）"
              aria-label="标签"
            />
            <select
              v-model="parentId"
              class="field-input"
              style="width: 200px"
              aria-label="父节点"
            >
              <option :value="null">（根节点）</option>
              <option v-for="row in parentOptions" :key="row.meta.id" :value="row.meta.id">
                {{ '　'.repeat(row.depth) }}{{ row.meta.title || '（未命名）' }}
              </option>
            </select>
          </div>

          <textarea
            v-model="body"
            class="field-input mt-4 w-full font-mono"
            rows="16"
            placeholder="# 正文（Markdown）……"
          ></textarea>

          <div class="mt-4 flex flex-wrap items-center gap-3">
            <button
              class="btn-glow btn-primary"
              type="button"
              :disabled="busy || !linkOk || !dirty"
              @click="save"
            >
              {{ busy ? '处理中…' : '保存' }}
            </button>
            <button
              v-if="!isPublished"
              class="btn-glow btn-sm"
              type="button"
              :disabled="busy || !linkOk"
              title="生成分享短链：匿名可读，可随时撤销"
              @click="publish"
            >
              发布分享
            </button>
            <button
              v-else
              class="btn-glow btn-sm"
              type="button"
              :disabled="busy || !linkOk"
              @click="unpublish"
            >
              撤销发布
            </button>
            <button class="kind-btn" type="button" :disabled="busy || !linkOk" @click="removeDoc">
              删除
            </button>
            <span v-if="!linkOk" class="text-xs text-[var(--warning)]">
              离线置灰：知识库不进离线协议（D-24）
            </span>
          </div>

          <div
            v-if="isPublished && shareUrl"
            class="mt-4 flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border)] p-3"
          >
            <span class="text-xs text-[var(--text-muted)]">公开短链（匿名可读，撤销即失效）：</span>
            <code class="text-xs">{{ absoluteShareUrl }}</code>
            <button class="kind-btn" type="button" @click="copyShare">复制</button>
            <a class="kind-btn" :href="shareUrl" target="_blank" rel="noopener">打开</a>
            <span class="text-xs text-[var(--text-muted)]">
              阅览 / 下载 / 分享次数已在服务端计数（同 IP 同日 view 去重）
            </span>
          </div>
        </GlassCard>

        <GlassCard v-else :level="2" class="p-6">
          <div class="empty-state">
            <p class="m-0">从左侧选择一篇文档开始编辑</p>
            <p class="m-0 text-xs">或点「+ 新建」创建；每次保存自动落一版快照。</p>
          </div>
        </GlassCard>

        <!-- 版本历史 -->
        <GlassCard v-if="doc && versions.length" :level="2" class="p-6">
          <header class="zone-head">
            <span class="zone-tick" aria-hidden="true"></span>
            <h3 class="zone-title">版本历史</h3>
            <span class="zone-meta">恢复 = 旧内容写回再落一版（历史不可变）</span>
          </header>
          <div class="mt-4 flex flex-col gap-2">
            <div
              v-for="v in versionsDesc"
              :key="v.version_no"
              class="rounded-lg border border-[var(--border)] px-3 py-2"
            >
              <div class="flex flex-wrap items-center gap-3">
                <span class="font-mono text-sm">v{{ v.version_no }}</span>
                <span class="truncate text-sm">{{ v.title || '（未命名）' }}</span>
                <span class="text-xs text-[var(--text-muted)]">
                  {{ v.created_at ? prettyDateTime(v.created_at) : '' }}
                </span>
                <div class="ml-auto flex gap-2">
                  <button class="kind-btn" type="button" @click="togglePreview(v.version_no)">
                    {{ previewNo === v.version_no ? '收起' : '预览' }}
                  </button>
                  <button
                    class="kind-btn"
                    type="button"
                    :disabled="busy || !linkOk"
                    @click="rollback(v.version_no)"
                  >
                    恢复此版本
                  </button>
                </div>
              </div>
              <pre
                v-if="previewNo === v.version_no"
                class="mt-2 max-h-56 overflow-auto whitespace-pre-wrap break-words rounded bg-black/20 p-3 text-xs"
                >{{ previewBody(v.version_no) }}</pre>
            </div>
          </div>
        </GlassCard>
      </div>
    </div>
  </div>
</template>

<style scoped>
.kb-node {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.kb-node-toggle {
  width: 16px;
  flex: none;
  color: var(--text-muted);
  font-size: 11px;
  line-height: 1;
  text-align: center;
}

.kb-node-dot {
  width: 16px;
  flex: none;
}

.kb-node-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
  padding: 4px 8px;
  border-radius: 8px;
  font-size: 13px;
  text-align: left;
  color: var(--text-secondary);
  transition: background 0.15s ease;
}

.kb-node-title:hover {
  background: var(--field-bg);
}

.kb-node-title.active {
  background: var(--grad-brand-soft);
  color: var(--text-primary);
  font-weight: 600;
}

.kb-node-pub {
  flex: none;
  font-size: 8px;
  color: var(--success);
}
</style>