<script setup lang="ts">
import { ref, watch } from 'vue'

import GlowButton from '@/components/ui/GlowButton.vue'
import Segmented from '@/components/ui/Segmented.vue'
import { fetchSuggest } from '@/api/ai'
import type { LogCreatePayload, LogEntry, LogType, Priority } from '@/types/log'
import { LOG_TYPES, PRIORITIES } from '@/types/log'
import { LOG_TYPE_META, PRIORITY_META } from '@/utils/logMeta'

const props = withDefaults(
  defineProps<{
    initial?: LogEntry | null
    submitLabel?: string
    loading?: boolean
    compact?: boolean
    /** 收起态：只保留标题 + 状态/优先级 + 提交，其余字段折叠（快速记录默认态） */
    minimal?: boolean
  }>(),
  { initial: null, submitLabel: '保存记录', loading: false, compact: false, minimal: false },
)
const emit = defineEmits<{ submit: [payload: LogCreatePayload] }>()

const title = ref('')
const type = ref<LogType>('done')
const priority = ref<Priority>('normal')
const project = ref('')
const detail = ref('')
const dueDate = ref('')
const link = ref('')
const tagsText = ref('')
const error = ref('')
const suggesting = ref(false)
const suggestHint = ref('')
const titleEl = ref<HTMLInputElement | null>(null)

/** 供空态 CTA 等外部入口直接聚焦标题输入 */
defineExpose({ focusTitle: () => titleEl.value?.focus() })

const typeOptions = LOG_TYPES.map((t) => ({ value: t, label: LOG_TYPE_META[t].label }))
const priorityOptions = PRIORITIES.map((p) => ({ value: p, label: PRIORITY_META[p].label }))

watch(
  () => props.initial,
  (log) => {
    title.value = log?.title ?? ''
    type.value = log?.type ?? 'done'
    priority.value = (log?.priority as Priority) ?? 'normal'
    project.value = log?.project ?? ''
    detail.value = log?.detail ?? ''
    dueDate.value = log?.due_date ?? ''
    link.value = log?.link ?? ''
    tagsText.value = log?.tags.join(', ') ?? ''
    error.value = ''
    suggestHint.value = ''
  },
  { immediate: true },
)

function parseTags(): string[] {
  return tagsText.value
    .split(/[,，\s]+/)
    .map((t) => t.trim())
    .filter(Boolean)
}

async function onSuggest() {
  if (!title.value.trim()) {
    error.value = '先填写标题，AI 才能给出建议'
    return
  }
  suggesting.value = true
  try {
    const result = await fetchSuggest(title.value.trim(), detail.value.trim())
    if (result.tags.length) tagsText.value = result.tags.join(', ')
    if (result.project) project.value = result.project
    type.value = result.type
    suggestHint.value = `AI 已建议：${result.tags.map((t) => `#${t}`).join(' ')} · ${LOG_TYPE_META[result.type].label}`
  } catch {
    suggestHint.value = 'AI 建议失败，可手动填写'
  } finally {
    suggesting.value = false
  }
}

function onSubmit() {
  if (!title.value.trim()) {
    error.value = '标题不能为空'
    return
  }
  error.value = ''
  emit('submit', {
    title: title.value.trim(),
    type: type.value,
    detail: detail.value.trim(),
    project: project.value.trim(),
    priority: priority.value,
    due_date: dueDate.value,
    link: link.value.trim(),
    tags: parseTags(),
  })
  if (!props.initial) {
    title.value = ''
    project.value = ''
    detail.value = ''
    dueDate.value = ''
    link.value = ''
    tagsText.value = ''
    suggestHint.value = ''
  }
}
</script>

<template>
  <form class="flex flex-col gap-4" @submit.prevent="onSubmit">
    <div>
      <label class="field-label" for="log-title">事项标题 *</label>
      <input
        id="log-title"
        ref="titleEl"
        v-model="title"
        class="field-input"
        placeholder="例如：完成 API 接口设计"
      />
    </div>

    <div class="flex flex-wrap gap-4">
      <div>
        <span class="field-label">状态类型</span>
        <Segmented v-model="type" :options="typeOptions" />
      </div>
      <div>
        <span class="field-label">优先级</span>
        <Segmented v-model="priority" :options="priorityOptions" />
      </div>
    </div>

    <div :class="['form-more', { open: !minimal }]">
      <div class="form-more-inner">
        <div class="form-more-body">
          <div class="grid gap-4 sm:grid-cols-2">
            <div>
              <label class="field-label" for="log-project">所属项目</label>
              <input id="log-project" v-model="project" class="field-input" placeholder="可选" />
            </div>
            <div>
              <label class="field-label" for="log-due">截止日期</label>
              <input id="log-due" v-model="dueDate" type="date" class="field-input" />
            </div>
          </div>

          <div class="grid gap-4 sm:grid-cols-2">
            <div>
              <label class="field-label" for="log-tags">标签（逗号分隔）</label>
              <input
                id="log-tags"
                v-model="tagsText"
                class="field-input"
                placeholder="backend, 联调"
              />
            </div>
            <div>
              <label class="field-label" for="log-link">关联链接</label>
              <input id="log-link" v-model="link" class="field-input" placeholder="PR / 文档 URL" />
            </div>
          </div>

          <div v-if="!compact">
            <label class="field-label" for="log-detail">详细描述 / 备注</label>
            <textarea
              id="log-detail"
              v-model="detail"
              class="field-input"
              placeholder="可选"
            ></textarea>
          </div>
        </div>
      </div>
    </div>

    <p v-if="suggestHint" class="suggest-hint m-0 text-xs">{{ suggestHint }}</p>
    <p v-if="error" class="form-error m-0 text-xs">{{ error }}</p>

    <div class="flex gap-3">
      <GlowButton class="flex-1" type="submit" :loading="loading">{{ submitLabel }}</GlowButton>
      <button
        class="btn-glow btn-ghost btn-sm suggest-btn"
        type="button"
        :disabled="suggesting"
        @click="onSuggest"
      >
        {{ suggesting ? 'AI 思考中…' : '✦ AI 智能填充' }}
      </button>
    </div>
  </form>
</template>
