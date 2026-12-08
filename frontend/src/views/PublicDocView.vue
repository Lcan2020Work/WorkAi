<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import client from '@/api/client'
import { fetchPublicDocument } from '@/api/knowledge'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import type { PublicDocument } from '@/types/knowledge'
import { prettyDateTime } from '@/utils/date'
import { renderMarkdownLines, type MdLine } from '@/utils/mdLite'

/**
 * 公开分享页（M3-D，知识库与度量 §六）——**匿名可读**。
 *
 * - 普通路由但不进工作台布局、不过登录守卫：短链即凭据（token_urlsafe(16) 不可枚举），
 *   与 `/api/v1/pub/{token}` 同口径；撤销发布后旧链 404 → 本页显示「链接已失效」；
 * - 打开页面即计一次 view（服务端按「同 IP + 同文档 + 本地日」去重）；
 *   「下载原文」每次计一次 download（`/pub/{token}/download`）；
 * - 渲染复用 utils/mdLite（纯插值，无 v-html，杜绝注入）。
 */
const route = useRoute()
const token = String(route.params.token ?? '')

const doc = ref<PublicDocument | null>(null)
const lines = ref<MdLine[]>([])
const loading = ref(true)
const failed = ref(false)

const downloadUrl = computed(() => client.getUri({ url: `/pub/${token}/download` }))

onMounted(async () => {
  try {
    const data = await fetchPublicDocument(token)
    doc.value = data
    lines.value = renderMarkdownLines(data.body || '')
    document.title = data.title ? `${data.title} · WorkAi 分享` : 'WorkAi 分享'
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="pub-page">
    <GlassCard v-if="loading" :level="2" class="pub-card p-8">
      <div class="flex flex-col gap-3">
        <Skeleton height="28px" />
        <Skeleton height="180px" />
      </div>
    </GlassCard>

    <GlassCard v-else-if="failed" :level="2" class="pub-card p-8 text-center">
      <h1 class="m-0 text-lg font-semibold">链接不存在或已撤销</h1>
      <p class="m-0 mt-2 text-sm text-[var(--text-muted)]">
        该分享可能已被作者撤销（撤销后旧链接立即失效）。
      </p>
    </GlassCard>

    <GlassCard v-else-if="doc" :level="2" class="pub-card p-8">
      <header class="mb-5 border-b border-[var(--border)] pb-4">
        <h1 class="m-0 text-xl font-semibold">{{ doc.title || '（未命名文档）' }}</h1>
        <p class="m-0 mt-2 text-xs text-[var(--text-muted)]">
          <template v-if="doc.author">{{ doc.author }} · </template>
          <template v-if="doc.published_at">发布于 {{ prettyDateTime(doc.published_at) }}</template>
          · 由 WorkAi 分享
        </p>
      </header>

      <div class="flex flex-col gap-2">
        <p
          v-for="(line, i) in lines"
          :key="i"
          :class="['report-line m-0', `report-${line.kind}`]"
        >
          <template v-for="(part, j) in line.parts" :key="j">
            <strong v-if="part.strong">{{ part.text }}</strong>
            <template v-else>{{ part.text }}</template>
          </template>
        </p>
      </div>

      <footer class="mt-6 flex items-center gap-3 border-t border-[var(--border)] pt-4">
        <a class="btn-glow btn-sm" :href="downloadUrl">下载原文 .md</a>
        <span class="text-xs text-[var(--text-muted)]">匿名只读 · 无评论与统计明细</span>
      </footer>
    </GlassCard>
  </div>
</template>

<style scoped>
.pub-page {
  min-height: 100vh;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 48px 16px;
}

.pub-card {
  width: 100%;
  max-width: 760px;
}
</style>