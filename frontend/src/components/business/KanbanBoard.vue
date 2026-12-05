<script setup lang="ts">
import { computed, ref } from 'vue'

import type { LogEntry, LogType } from '@/types/log'
import { formatDuration, isOverdue, LOG_TYPE_META, PRIORITY_META } from '@/utils/logMeta'
import type { Priority } from '@/types/log'

const props = defineProps<{ logs: LogEntry[] }>()
const emit = defineEmits<{ move: [id: number, type: LogType]; edit: [log: LogEntry] }>()

const COLUMNS: LogType[] = ['todo', 'doing', 'blocked', 'done']

const columns = computed(() =>
  COLUMNS.map((type) => ({
    type,
    items: props.logs.filter((l) => l.type === type),
  })),
)

const dragId = ref<number | null>(null)
const overCol = ref<LogType | null>(null)

function onDrop(type: LogType) {
  if (dragId.value != null) emit('move', dragId.value, type)
  dragId.value = null
  overCol.value = null
}
</script>

<template>
  <div class="kanban-grid">
    <div
      v-for="(col, ci) in columns"
      :key="col.type"
      :class="['kanban-col', 'stagger-in', overCol === col.type ? 'drag-over' : '']"
      :style="{ '--i': ci }"
      @dragover.prevent="overCol = col.type"
      @dragleave="overCol = overCol === col.type ? null : overCol"
      @drop.prevent="onDrop(col.type)"
    >
      <div class="kanban-head">
        <span :class="['kanban-orb', `tone-${LOG_TYPE_META[col.type].tone}`]">
          {{ LOG_TYPE_META[col.type].icon }}
        </span>
        <span class="flex-1">{{ LOG_TYPE_META[col.type].label }}</span>
        <span class="kanban-count">{{ col.items.length }}</span>
      </div>

      <div class="kanban-body">
        <div
          v-for="(log, i) in col.items"
          :key="log.id"
          class="kanban-card glass-2 stagger-in"
          :style="{ '--i': Math.min(i + 1, 8) }"
          draggable="true"
          @dragstart="dragId = log.id"
          @dragend="dragId = null"
          @click="emit('edit', log)"
        >
          <div class="flex items-start gap-2">
            <span
              v-if="log.priority !== 'normal'"
              :class="['kanban-prio', `tone-${PRIORITY_META[log.priority as Priority].tone}`]"
              :title="PRIORITY_META[log.priority as Priority].label"
            >
              {{ PRIORITY_META[log.priority as Priority].icon }}
            </span>
            <span class="min-w-0 flex-1 text-[13px] font-semibold leading-snug">{{
              log.title
            }}</span>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            <span v-for="tag in log.tags.slice(0, 2)" :key="tag" class="tag-chip"># {{ tag }}</span>
            <span v-if="log.duration_min" class="chip dur-chip"
              >⏱ {{ formatDuration(log.duration_min) }}</span
            >
            <span v-if="isOverdue(log)" class="chip due-overdue">已过截止</span>
          </div>
        </div>
        <div v-if="!col.items.length" class="kanban-empty">拖拽卡片到此处流转</div>
      </div>
    </div>
  </div>
</template>
