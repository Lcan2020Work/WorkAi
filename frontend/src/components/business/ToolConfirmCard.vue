<script setup lang="ts">
/**
 * 工具确认卡（M4b-B，AI助手与数据管理 §4.3 / D-30）。
 *
 * 纪律：参数一律来自 propose 事件的 `tool_args`（唯一来源，前端不自行拼接）；
 * 状态机 proposed → executed / rejected / expired 只渲染不回改——状态以服务端为准
 * （confirm 幂等返回既有结果）。
 */
import { computed } from 'vue'

import GlowButton from '@/components/ui/GlowButton.vue'
import type { AssistantMessage, ToolName, ToolStatus } from '@/types/assistant'

const props = defineProps<{
  message: AssistantMessage
  busy?: boolean
}>()

const emit = defineEmits<{
  confirm: [toolCallId: string]
  reject: [toolCallId: string]
}>()

const TOOL_LABEL: Record<ToolName, string> = {
  create_task: '创建任务',
  update_task_status: '更新任务状态',
  write_review_draft: '写复盘草稿',
  archive_material: '归档资料',
  query_stats: '查询统计',
}

/** 参数键本地化（与 tools.py 的参数 schema 对齐；未知键原样显示）。 */
const ARG_LABEL: Record<string, string> = {
  title: '标题',
  work_date: '工作日期',
  due_date: '截止日期',
  priority: '优先级',
  project: '项目',
  task_id: '任务 ID',
  status: '状态',
  date: '日期',
  sections: '四栏内容',
  material_id: '资料 ID',
  period: '周期',
}

const VALUE_LABEL: Record<string, string> = {
  done: '完成',
  doing: '进行中',
  todo: '待办',
  blocked: '阻塞',
  urgent: '紧急',
  important: '重要',
  normal: '普通',
  low: '低',
  today: '今日',
  week: '本周',
}

const STATUS_META: Record<ToolStatus, { label: string; tone: string }> = {
  proposed: { label: '待确认', tone: 'tone-amber' },
  executed: { label: '已执行', tone: 'tone-emerald' },
  rejected: { label: '已拒绝', tone: 'tone-rose' },
  expired: { label: '已过期', tone: 'tone-slate' },
}

const toolName = computed<ToolName>(() => props.message.tool_name ?? 'create_task')
const status = computed<ToolStatus>(() => props.message.tool_status ?? 'proposed')
const statusMeta = computed(() => STATUS_META[status.value])

/** 参数行：sections 之类的对象值展开成「键：值」多行。 */
const argRows = computed(() => {
  const rows: { key: string; label: string; value: string }[] = []
  const args = props.message.tool_args ?? {}
  for (const [key, raw] of Object.entries(args)) {
    const label = ARG_LABEL[key] ?? key
    if (raw == null || raw === '') continue
    if (typeof raw === 'object') {
      for (const [subKey, subVal] of Object.entries(raw as Record<string, unknown>)) {
        if (subVal == null || subVal === '') continue
        rows.push({ key: `${key}.${subKey}`, label: `${label}·${subKey}`, value: String(subVal) })
      }
    } else {
      const text = String(raw)
      rows.push({ key, label, value: VALUE_LABEL[text] ?? text })
    }
  }
  return rows
})

/** 执行结果 / 拒绝原因（脱敏字段原样展示）。 */
const resultRows = computed(() => {
  const result = props.message.tool_result
  if (!result || status.value === 'proposed') return []
  return Object.entries(result)
    .filter(([, v]) => v != null && v !== '')
    .map(([key, v]) => ({
      key,
      label: ARG_LABEL[key] ?? key,
      value:
        key === 'status' && typeof v === 'string'
          ? (VALUE_LABEL[v] ?? v)
          : typeof v === 'object'
            ? JSON.stringify(v)
            : String(VALUE_LABEL[String(v)] ?? v),
    }))
})
</script>

<template>
  <div class="tool-card glass-1 mt-3 rounded-2xl p-4">
    <div class="flex flex-wrap items-center gap-2">
      <span class="glow-orb h-6 w-6 shrink-0 text-[10px] font-bold">⚙</span>
      <span class="text-sm font-semibold">{{ TOOL_LABEL[toolName] }}</span>
      <span :class="['status-badge', statusMeta.tone]">{{ statusMeta.label }}</span>
      <span class="ml-auto text-[11px] section-muted">AI 写操作 · 需人工确认</span>
    </div>

    <dl v-if="argRows.length" class="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
      <template v-for="row in argRows" :key="row.key">
        <dt class="section-muted">{{ row.label }}</dt>
        <dd class="break-all">{{ row.value }}</dd>
      </template>
    </dl>

    <dl
      v-if="resultRows.length"
      class="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 border-t border-white/10 pt-3 text-xs"
    >
      <template v-for="row in resultRows" :key="row.key">
        <dt class="section-muted">{{ row.label }}</dt>
        <dd class="break-all">{{ row.value }}</dd>
      </template>
    </dl>

    <div v-if="status === 'proposed'" class="mt-3 flex gap-2">
      <GlowButton :loading="busy" @click="emit('confirm', message.tool_call_id!)">
        确认执行
      </GlowButton>
      <button
        class="btn-glow btn-ghost btn-sm"
        type="button"
        :disabled="busy"
        @click="emit('reject', message.tool_call_id!)"
      >
        拒绝
      </button>
    </div>
  </div>
</template>