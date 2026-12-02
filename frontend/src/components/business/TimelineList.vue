<script setup lang="ts">
import { computed } from 'vue'

import StatusBadge from '@/components/ui/StatusBadge.vue'
import type { LogEntry } from '@/types/log'
import { prettyDate, prettyTime } from '@/utils/date'
import { formatDuration, LOG_TYPE_META } from '@/utils/logMeta'

const props = defineProps<{ logs: LogEntry[] }>()

interface Group {
  date: string
  items: LogEntry[]
}

const groups = computed<Group[]>(() => {
  const map = new Map<string, LogEntry[]>()
  for (const log of props.logs) {
    const list = map.get(log.date)
    if (list) list.push(log)
    else map.set(log.date, [log])
  }
  return [...map.entries()].map(([date, items]) => ({ date, items }))
})
</script>

<template>
  <div class="timeline">
    <section
      v-for="(group, gi) in groups"
      :key="group.date"
      class="tl-group stagger-in"
      :style="{ '--i': Math.min(gi, 8) }"
    >
      <header class="tl-date">
        <span class="tl-date-dot"></span>
        {{ prettyDate(group.date) }}
        <span class="tl-date-count">{{ group.items.length }} 条</span>
      </header>

      <div class="tl-items">
        <article v-for="log in group.items" :key="log.id" class="tl-row">
          <span :class="['tl-node', `tone-${LOG_TYPE_META[log.type].tone}`]">
            {{ LOG_TYPE_META[log.type].icon }}
          </span>
          <div class="tl-body">
            <div class="flex flex-wrap items-center gap-2">
              <span class="tl-time">{{ prettyTime(log.created_at) }}</span>
              <h4 class="m-0 text-sm font-semibold">{{ log.title }}</h4>
              <StatusBadge :type="log.type" />
              <span v-if="log.project" class="proj-chip">{{ log.project }}</span>
              <span v-if="log.duration_min" class="chip dur-chip">
                ⏱ {{ formatDuration(log.duration_min) }}
              </span>
            </div>
            <p v-if="log.detail" class="m-0 mt-1 text-[13px] log-detail">{{ log.detail }}</p>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>
