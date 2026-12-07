<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { reindex, search } from '@/api/search'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import {
  SEARCH_ENTITIES,
  SEARCH_ENTITY_LABELS,
  type SearchEntity,
  type SearchResult,
} from '@/types/search'
import { fadeEnter, fadeLeave } from '@/utils/motion'

/**
 * 全局搜索页（M2-D，信息管理 §六.1）。
 *
 * 三条纪律：
 * 1. **服务端 FTS5 是唯一检索源**：`search_index` 是派生数据（D-20），不参与同步；
 *    断网时没有本地副本可查——如实提示「需联网」，不排队注定过期的查询。
 * 2. **空查询不发请求**：服务端对空白 `q` 回 422（SEARCH_QUERY_REQUIRED），
 *    页面先 trim 再防抖，不把用户打字过程变成一串红色报错。
 * 3. **reindex 是兜底而不是功能**：legacy 双写桥绕过服务层写入的行靠它收敛；
 *    放在页脚角落，不占主流程。
 */
const route = useRoute()
const router = useRouter()
const offline = useOfflineStore()
const toast = useToastStore()

type Scope = 'all' | SearchEntity
const scopeOptions: { value: Scope; label: string }[] = [
  { value: 'all', label: '全部' },
  ...SEARCH_ENTITIES.map((e) => ({ value: e as Scope, label: SEARCH_ENTITY_LABELS[e] })),
]

const query = ref('')
const scope = ref<Scope>('all')
const loading = ref(false)
const searched = ref(false)
const result = ref<SearchResult | null>(null)
const reindexing = ref(false)

const online = computed(() => offline.online && offline.backendUp !== false)
const keyword = computed(() => query.value.trim())

/** 分组顺序固定四组（任务最先）；`types` 过滤只保留被选中的组。 */
const groups = computed(() => {
  const hit = result.value
  if (!hit) return []
  return (scope.value === 'all' ? SEARCH_ENTITIES : [scope.value])
    .map((entity) => ({ entity, group: hit.groups[entity] }))
    .filter((g) => g.group !== undefined)
})

const totalHits = computed(() => groups.value.reduce((sum, g) => sum + g.group.total, 0))

/** 命中 → 所在明细页（M2 范围内均为列表页，不做单条深链）。 */
const ENTITY_ROUTES: Record<SearchEntity, string> = {
  task: '/tasks/today',
  capture: '/inbox',
  material: '/materials',
  file: '/files',
}

let timer: ReturnType<typeof setTimeout> | undefined

async function runSearch() {
  if (!keyword.value) {
    result.value = null
    searched.value = false
    return
  }
  if (!online.value) {
    result.value = null
    searched.value = true
    return
  }
  loading.value = true
  try {
    result.value = await search(keyword.value)
    searched.value = true
  } catch (err) {
    result.value = null
    toast.pushError(err, '搜索失败')
  } finally {
    loading.value = false
  }
}

/** 输入防抖 300ms；类型切换立即重查（结果已被过滤，不需要再等）。 */
watch(query, () => {
  clearTimeout(timer)
  timer = setTimeout(() => void runSearch(), 300)
})

watch(scope, () => {
  clearTimeout(timer)
  void runSearch()
})

function go(hit: { entity: SearchEntity }) {
  void router.push(ENTITY_ROUTES[hit.entity])
}

async function onReindex() {
  if (reindexing.value || !online.value) return
  reindexing.value = true
  try {
    const counts = await reindex()
    if (counts) {
      const total = Object.values(counts).reduce((a, b) => a + b, 0)
      toast.push(`索引已重建：${total} 条`, 'success')
    }
    await runSearch()
  } catch (err) {
    toast.pushError(err, '重建索引失败')
  } finally {
    reindexing.value = false
  }
}

onMounted(async () => {
  // 命令面板「搜索：xxx」跳过来时带 ?q=
  const initial = String(route.query.q ?? '').trim()
  if (initial) {
    query.value = initial
    // watch 防抖会接上；这里直接查一次省 300ms 的等待感
    clearTimeout(timer)
    await runSearch()
  } else {
    searched.value = false
  }
})

onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-end gap-4">
        <div class="min-w-0 flex-1">
          <label class="field-label" for="search-input">全局搜索</label>
          <input
            id="search-input"
            v-model="query"
            class="field-input w-full"
            type="search"
            placeholder="搜任务 / 灵感 / 资料 / 文件名……"
            autocomplete="off"
          />
        </div>
        <div>
          <span class="field-label">范围</span>
          <Segmented v-model="scope" :options="scopeOptions" />
        </div>
      </div>
      <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
        FTS5 索引在服务端（派生数据不参与同步，D-20）：离线时搜索需等待联网；结果点击进入对应明细页。
      </p>
    </GlassCard>

    <GlassCard :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">搜索结果</h3>
        <span v-if="searched && keyword" class="zone-meta">共 {{ totalHits }} 条</span>
        <button
          class="kind-btn ml-auto"
          type="button"
          :disabled="reindexing || !online"
          :title="online ? '全量重建 FTS 索引（修复桥接漂移）' : '需联网'"
          @click="onReindex"
        >
          {{ reindexing ? '重建中…' : '重建索引' }}
        </button>
      </header>

      <div v-if="!online" class="empty-state">
        <p class="m-0">当前离线：搜索依赖服务端索引，联网后可用；本地数据不受影响。</p>
      </div>
      <div v-else-if="loading" class="flex flex-col gap-3">
        <Skeleton height="52px" />
        <Skeleton height="52px" />
        <Skeleton height="52px" />
      </div>
      <div v-else-if="!keyword" class="empty-state">
        <p class="m-0">输入关键词开始搜索（支持中文子词：搜「锚点」能命中「检索锚点任务」）。</p>
      </div>
      <div v-else-if="searched && !totalHits" class="empty-state">
        <p class="m-0">没有命中「{{ keyword }}」的记录——换个词，或确认内容是否已入库。</p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="totalHits" key="hits" class="flex flex-col gap-5">
          <section v-for="g in groups" :key="g.entity">
            <header class="zone-head" style="margin-bottom: 6px">
              <span class="chip">{{ SEARCH_ENTITY_LABELS[g.entity] }}</span>
              <span class="zone-meta">共 {{ g.group.total }} 条<template v-if="g.group.total > g.group.items.length">，显示前 {{ g.group.items.length }} 条</template></span>
            </header>
            <div class="flex flex-col gap-2">
              <button
                v-for="(hit, i) in g.group.items"
                :key="`${hit.entity}-${hit.id}`"
                class="outcome-row stagger-in text-left"
                :style="{ '--i': Math.min(i, 8) }"
                type="button"
                @click="go(hit)"
              >
                <div class="outcome-main">
                  <span class="outcome-title">{{ hit.title }}</span>
                  <span v-if="hit.snippet" class="truncate text-xs text-[var(--text-muted)]">· {{ hit.snippet }}</span>
                  <span class="ml-auto text-xs text-[var(--text-muted)]">#{{ hit.id }}</span>
                </div>
              </button>
            </div>
          </section>
        </div>
      </Transition>
    </GlassCard>
  </div>
</template>