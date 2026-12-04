<script setup lang="ts">
import { computed, ref } from 'vue'

import StatusBadge from '@/components/ui/StatusBadge.vue'
import type { LogEntry, Priority } from '@/types/log'
import { prettyTime } from '@/utils/date'
import { formatDuration, isOverdue, LOG_TYPE_META, PRIORITY_META } from '@/utils/logMeta'

const props = withDefaults(
  defineProps<{
    log: LogEntry
    showActions?: boolean
    /** B3/D-8：tasks 消费点传 false——TaskOut 不露计时字段（TD-30），计时入口随 B5 恢复。 */
    showTimer?: boolean
    /** B3/D-8：tasks 消费点传 false——/tasks 无子任务 CRUD 端点，只读展示，随 B5 恢复。 */
    subtaskEditable?: boolean
  }>(),
  { showActions: false, showTimer: true, subtaskEditable: true },
)
const emit = defineEmits<{
  edit: [log: LogEntry]
  remove: [id: number]
  timer: [log: LogEntry]
  subtaskAdd: [logId: number, title: string]
  subtaskToggle: [logId: number, subtaskId: number, done: boolean]
  subtaskRemove: [logId: number, subtaskId: number]
}>()

const expanded = ref(false)
const newSub = ref('')

const running = computed(() => !!props.log.start_time && !props.log.end_time)
const overdue = computed(() => isOverdue(props.log))
const doneCount = computed(() => props.log.subtasks.filter((s) => s.done).length)
const priority = computed(() => PRIORITY_META[props.log.priority as Priority])
const duration = computed(() => formatDuration(props.log.duration_min))

function submitSub() {
  const title = newSub.value.trim()
  if (!title) return
  emit('subtaskAdd', props.log.id, title)
  newSub.value = ''
}
</script>

<template>
  <div class="log-card group flex items-start gap-4 rounded-[var(--radius-md)] p-4">
    <span :class="['log-orb', `tone-${LOG_TYPE_META[log.type].tone}`]">
      {{ LOG_TYPE_META[log.type].icon }}
    </span>

    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-2">
        <h4
          class="m-0 text-[15px] font-semibold"
          :class="log.type === 'done' ? 'line-through opacity-70' : ''"
        >
          {{ log.title }}
        </h4>
        <StatusBadge :type="log.type" />
        <span
          v-if="log.priority !== 'normal' && priority"
          :class="['chip', `tone-${priority.tone}`]"
        >
          {{ priority.icon }} {{ priority.label }}
        </span>
        <span v-if="log.project" class="proj-chip">{{ log.project }}</span>
        <span v-if="log.due_date" :class="['chip', overdue ? 'due-overdue' : 'due-chip']">
          ⏰ {{ log.due_date.slice(5) }}{{ overdue ? ' · 已过截止' : '' }}
        </span>
        <span v-if="duration" class="chip dur-chip">⏱ {{ duration }}</span>
        <span v-if="running" class="chip running-chip"><i class="running-dot"></i>计时中</span>
        <a
          v-if="log.link"
          :href="log.link"
          target="_blank"
          rel="noopener noreferrer"
          class="chip link-chip"
        >
          🔗 链接
        </a>
      </div>

      <p v-if="log.detail" class="mt-2 mb-0 text-sm leading-relaxed log-detail">
        {{ log.detail }}
      </p>

      <div v-if="log.tags.length" class="mt-2 flex flex-wrap gap-2">
        <span v-for="tag in log.tags" :key="tag" class="tag-chip"># {{ tag }}</span>
      </div>

      <div v-if="log.subtasks.length || expanded" class="mt-3 subtask-box">
        <button class="subtask-toggle" type="button" @click="expanded = !expanded">
          <span class="subtask-caret" :class="{ open: expanded }">▸</span>
          子任务 {{ doneCount }}/{{ log.subtasks.length }}
        </button>
        <div v-show="expanded" class="mt-2 flex flex-col gap-2">
          <div v-for="sub in log.subtasks" :key="sub.id" class="subtask-item">
            <button
              class="subtask-check"
              type="button"
              :class="{ done: !!sub.done }"
              :disabled="!subtaskEditable"
              :aria-label="sub.done ? '标记未完成' : '标记完成'"
              @click="subtaskEditable && emit('subtaskToggle', log.id, sub.id, !sub.done)"
            >
              {{ sub.done ? '✓' : '' }}
            </button>
            <span class="flex-1 truncate" :class="sub.done ? 'line-through opacity-60' : ''">
              {{ sub.title }}
            </span>
            <button
              v-if="subtaskEditable"
              class="subtask-del"
              type="button"
              aria-label="删除子任务"
              @click="emit('subtaskRemove', log.id, sub.id)"
            >
              ×
            </button>
          </div>
          <form v-if="subtaskEditable" class="subtask-add" @submit.prevent="submitSub">
            <input v-model="newSub" placeholder="添加子任务，回车确认" />
          </form>
          <p v-else class="m-0 mt-1 text-xs opacity-60">子任务只读 · 编辑入口随 B5 恢复</p>
        </div>
      </div>

      <div class="mt-2 text-xs log-time">{{ prettyTime(log.created_at) }}</div>
    </div>

    <div v-if="showActions" class="flex shrink-0 gap-2 log-actions">
      <button
        v-if="showTimer"
        class="btn-glow btn-ghost btn-sm"
        type="button"
        @click="emit('timer', log)"
      >
        {{ running ? '停止计时' : '开始计时' }}
      </button>
      <button class="btn-glow btn-ghost btn-sm" type="button" @click="emit('edit', log)">
        编辑
      </button>
      <button
        class="btn-glow btn-ghost btn-sm log-delete"
        type="button"
        @click="emit('remove', log.id)"
      >
        删除
      </button>
    </div>
  </div>
</template>
