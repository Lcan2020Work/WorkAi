<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { isQueuedError } from '@/api/client'
import {
  createCapture,
  discardCapture,
  fileCaptureToMaterial,
  fileCaptureToTask,
  listCaptures,
} from '@/api/info'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useInfoCacheStore } from '@/stores/infoCache'
import { useOfflineStore } from '@/stores/offline'
import { useOverviewStore } from '@/stores/overview'
import { useToastStore } from '@/stores/toast'
import {
  CAPTURE_KIND_LABELS,
  CAPTURE_STATUS_LABELS,
  type Capture,
  type CaptureKind,
  type CaptureStatus,
} from '@/types/info'
import { prettyDateTime } from '@/utils/date'
import { fadeEnter, fadeLeave } from '@/utils/motion'

/**
 * 灵感收集页（M2-B，信息管理 §七 `/inbox`）。
 *
 * 三条与协议直接相关的纪律：
 * 1. **在线写、离线入队**：录入走 `POST /captures`，断网由拦截器统一入队
 *    （`opFromRequest` 已认 `/captures`，M2-B 起不再降级 legacy 重放）。
 * 2. **跨表动作离线置灰**（D-19）：转任务 / 转资料会创另一张表的行，服务端协议
 *    明确不支持离线排队，按钮断网时必须禁用并标「需联网」——不拿半吊子本地模拟。
 *    丢弃（discard）是单表状态更新，可协议化为 update status=discarded，离线可用。
 * 3. **列表谓词与首屏 inbox 卡同口径**：默认 `status=pending`，`meta.total` 就是
 *    卡片上的 count（锚点见信息管理 §四）。
 *
 * M2-B 缓存：读源是 `infoCache`（computed），load() 只负责「拉页入缓存」；
 * 离线时 listCaptures 失败不弹错、不清屏——缓存行照样可见（离线只读可见）。
 */
const toast = useToastStore()
const offline = useOfflineStore()
const ov = useOverviewStore()
const info = useInfoCacheStore()

type Scope = 'pending' | 'all' | 'filed' | 'discarded'
const scope = ref<Scope>('pending')
const scopeOptions: { value: Scope; label: string }[] = [
  { value: 'pending', label: '待处理' },
  { value: 'all', label: '全部' },
  { value: 'filed', label: '已转出' },
  { value: 'discarded', label: '已丢弃' },
]

const rows = computed(() =>
  info.queryCaptures({ status: scope.value === 'all' ? undefined : scope.value }),
)
/** 在线时用服务端 meta.total（权威）；离线/失败时回落为缓存行数。 */
const onlineTotal = ref<number | null>(null)
const total = computed(() => onlineTotal.value ?? rows.value.length)
const loading = ref(true)
const saving = ref(false)
const actionId = ref<number | null>(null)

/** 录入框：kind 自动识别（http(s) 开头算链接），用户可手动切换。 */
const draft = ref('')
const draftKind = ref<CaptureKind>('text')
const inputEl = ref<HTMLTextAreaElement | null>(null)

const linkOk = computed(() => offline.online && offline.backendUp !== false)
/** D-19：跨表动作只在网络可用时提供，断网置灰（不是「先点了再说」）。 */
const actionsEnabled = computed(() => linkOk.value)

const pendingCount = computed(() =>
  scope.value === 'pending' ? total.value : rows.value.filter((r) => r.status === 'pending').length,
)

async function load() {
  loading.value = true
  await info.hydrate()
  try {
    const page = await listCaptures({
      status: scope.value === 'all' ? undefined : scope.value,
      size: 100,
    })
    await info.mirror('capture', page.items)
    onlineTotal.value = page.total
  } catch (err) {
    // 离线/后端掉线：不弹错、不清屏——读数回落为缓存行数
    if (linkOk.value) toast.pushError(err, '收件箱加载失败')
    onlineTotal.value = null
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load()
  void ov.refresh()
})

function onScopeChange() {
  void load()
}

function onDraftInput() {
  draftKind.value = /^https?:\/\//i.test(draft.value.trim()) ? 'link' : 'text'
}

async function submit() {
  const content = draft.value.trim()
  if (!content || saving.value) return
  saving.value = true
  try {
    await createCapture({
      kind: draftKind.value,
      content,
      url: draftKind.value === 'link' ? content : null,
    })
    draft.value = ''
    draftKind.value = 'text'
    toast.push('已记下，稍后处理', 'info')
    await load()
    void ov.refresh()
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已入队：清空输入避免重复录入；列表等联网后由队列补传
      draft.value = ''
      draftKind.value = 'text'
      await load()
    } else {
      toast.pushError(err, '记录失败')
    }
  } finally {
    saving.value = false
  }
}

/** 转任务：标题缺省取 content 首行（服务端 §三.1）；成功后 capture 变 filed。 */
async function toTask(row: Capture) {
  if (!actionsEnabled.value || actionId.value !== null) return
  actionId.value = row.id
  try {
    const result = await fileCaptureToTask(row.id, {}, `file-task-${row.id}-${Date.now()}`)
    if (result) {
      toast.push(`已转为任务「${result.task.title}」`, 'info')
      await load()
      void ov.refresh()
    }
  } catch (err) {
    toast.pushError(err, '转任务失败')
  } finally {
    actionId.value = null
  }
}

/** 转资料：默认 note 形态（title=首行、body=全文），在资料库可继续整理。 */
async function toMaterial(row: Capture) {
  if (!actionsEnabled.value || actionId.value !== null) return
  actionId.value = row.id
  try {
    const result = await fileCaptureToMaterial(row.id, {}, `file-material-${row.id}-${Date.now()}`)
    if (result) {
      toast.push(`已转为资料「${result.material.title}」`, 'info')
      await load()
      void ov.refresh()
    }
  } catch (err) {
    toast.pushError(err, '转资料失败')
  } finally {
    actionId.value = null
  }
}

async function discard(row: Capture) {
  if (actionId.value !== null) return
  actionId.value = row.id
  try {
    await discardCapture(row.id, `discard-${row.id}-${Date.now()}`)
    await load()
    void ov.refresh()
  } catch (err) {
    if (isQueuedError(err)) {
      // 单表状态更新已入队（update status=discarded），乐观行已变「已丢弃」
      toast.push('离线：丢弃已排队，联网后生效', 'info')
      await load()
    } else {
      toast.pushError(err, '丢弃失败')
    }
  } finally {
    actionId.value = null
  }
}

function statusTone(status: CaptureStatus): string {
  return status === 'pending' ? 'warning' : status === 'filed' ? 'success' : 'neutral'
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-end gap-4">
        <div class="min-w-0 flex-1">
          <label class="field-label" for="capture-input">
            快速收集
            <span class="ml-2 text-[var(--text-muted)]">Ctrl+Shift+Space</span>
          </label>
          <textarea
            id="capture-input"
            ref="inputEl"
            v-model="draft"
            class="field-input w-full"
            rows="2"
            placeholder="灵感、链接、待整理的一切……（回车提交）"
            :disabled="saving"
            @input="onDraftInput"
            @keydown.enter.exact.prevent="submit"
          ></textarea>
        </div>
        <div>
          <span class="field-label">类型</span>
          <Segmented
            v-model="draftKind"
            :options="[
              { value: 'text', label: '文本' },
              { value: 'link', label: '链接' },
            ]"
          />
        </div>
        <button
          class="btn-glow btn-primary btn-sm"
          type="button"
          :disabled="saving || !draft.trim()"
          @click="submit"
        >
          {{ saving ? '记录中…' : '记下' }}
        </button>
      </div>
      <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
        与首屏「待处理资料」卡同口径：<code>status=pending</code>，当前
        <strong>{{ pendingCount }}</strong> 条待处理
      </p>
    </GlassCard>

    <GlassCard :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">收件箱</h3>
        <span class="zone-meta">共 {{ total }} 条</span>
        <Segmented v-model="scope" :options="scopeOptions" @update:model-value="onScopeChange" />
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="56px" />
        <Skeleton height="56px" />
        <Skeleton height="56px" />
      </div>
      <div v-else-if="!rows.length" class="empty-state">
        <p class="m-0">
          {{ scope === 'pending' ? '收件箱是空的——把想到的第一件事记下来' : '这一档没有记录' }}
        </p>
        <button
          v-if="scope === 'pending'"
          class="btn-glow btn-primary btn-sm"
          type="button"
          @click="inputEl?.focus()"
        >
          记下第一条
        </button>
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
              <span class="chip">{{ CAPTURE_KIND_LABELS[row.kind] }}</span>
              <span
                :class="['status-badge', `tone-${statusTone(row.status)}`]"
              >
                {{ CAPTURE_STATUS_LABELS[row.status] }}
              </span>
              <span class="outcome-title" :title="row.content">{{ row.content }}</span>
              <a
                v-if="row.kind === 'link' && row.url"
                class="zone-link"
                :href="row.url"
                target="_blank"
                rel="noopener noreferrer"
              >打开链接</a>
              <span v-if="row.filed_ref" class="chip due-chip">
                {{ row.filed_as === 'task' ? '任务' : '资料' }} #{{ row.filed_ref }}
              </span>
              <span v-if="info.isPending(row)" class="chip due-chip" title="在离线队列中，联网后自动补传">待同步</span>
              <span class="ml-auto text-xs text-[var(--text-muted)]">
                {{ row.created_at ? prettyDateTime(row.created_at) : '—' }}
              </span>
            </div>
            <div v-if="row.status === 'pending'" class="flex shrink-0 gap-2">
              <button
                class="kind-btn on"
                type="button"
                :disabled="!actionsEnabled || actionId !== null"
                :title="actionsEnabled ? '转成任务（复用任务创建链路，进变更流）' : '需联网'"
                @click="toTask(row)"
              >
                转任务
              </button>
              <button
                class="kind-btn"
                type="button"
                :disabled="!actionsEnabled || actionId !== null"
                :title="actionsEnabled ? '转成资料（笔记形态入资料库）' : '需联网'"
                @click="toMaterial(row)"
              >
                转资料
              </button>
              <button
                class="kind-btn"
                type="button"
                :disabled="actionId !== null"
                :title="actionsEnabled ? '丢弃（单向，不留待办）' : '丢弃可离线排队'"
                @click="discard(row)"
              >
                丢弃
              </button>
            </div>
          </div>
        </div>
      </Transition>

      <p v-if="!actionsEnabled && rows.some((r) => r.status === 'pending')" class="m-0 mt-3 text-xs text-[var(--warning)]">
        当前离线：转任务 / 转资料需联网（跨表动作不进离线协议，D-19）；录入与丢弃仍可离线排队。
      </p>
    </GlassCard>
  </div>
</template>