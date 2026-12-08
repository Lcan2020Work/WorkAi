<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { generateReport } from '@/api/reports'
import type { ChatSource } from '@/types/chat'
import { REPORT_OPEN_EVENT } from '@/utils/fx'
import { modalEnter, modalLeave } from '@/utils/motion'
import { speak, stopSpeaking } from '@/utils/speech'
import { useToastStore } from '@/stores/toast'

type Range = 'day' | 'week'

interface ReportPart {
  text: string
  strong: boolean
}

interface ReportLine {
  kind: 'h' | 'li' | 'p'
  parts: ReportPart[]
}

const toast = useToastStore()

const open = ref(false)
const range = ref<Range>('day')
const markdown = ref('')
const source = ref<ChatSource | ''>('')
const loading = ref(false)

const lines = ref<ReportLine[]>([])

/** 极简 Markdown 渲染：标题 / 列表 / 加粗，纯插值输出避免注入风险。 */
function render(md: string) {
  lines.value = md
    .split('\n')
    .filter((l) => l.trim())
    .map((raw) => {
      const text = raw
        .trim()
        .replace(/^#+\s*/, '')
        .replace(/^[-*]\s*/, '')
      const parts: ReportPart[] = []
      let last = 0
      for (const m of text.matchAll(/\*\*(.+?)\*\*/g)) {
        const at = m.index ?? 0
        if (at > last) parts.push({ text: text.slice(last, at), strong: false })
        parts.push({ text: m[1], strong: true })
        last = at + m[0].length
      }
      if (last < text.length) parts.push({ text: text.slice(last), strong: false })
      const trimmed = raw.trim()
      const kind = trimmed.startsWith('#')
        ? 'h'
        : trimmed.startsWith('-') || trimmed.startsWith('*')
          ? 'li'
          : 'p'
      return { kind, parts }
    })
}

async function load() {
  loading.value = true
  try {
    // M3-C：数据源切到 /reports/generate（任务事实 + 复盘摘录；旧的 /ai/report 走 logs 源已弃用）
    const result = await generateReport(range.value)
    markdown.value = result.markdown
    source.value = result.source
    render(result.markdown)
  } catch {
    toast.push('报告生成失败', 'danger')
  } finally {
    loading.value = false
  }
}

function onOpen(e: Event) {
  const detail = (e as CustomEvent<{ range?: Range }>).detail
  range.value = detail?.range ?? 'day'
  open.value = true
  void load()
}

async function copy() {
  try {
    await navigator.clipboard.writeText(markdown.value)
    toast.push('报告已复制到剪贴板')
  } catch {
    toast.push('复制失败', 'danger')
  }
}

function readAloud() {
  if (!speak(markdown.value)) toast.push('当前浏览器不支持语音朗读', 'info')
}

function close() {
  open.value = false
  stopSpeaking()
}

function switchRange(r: Range) {
  range.value = r
  void load()
}

onMounted(() => window.addEventListener(REPORT_OPEN_EVENT, onOpen))
onBeforeUnmount(() => {
  window.removeEventListener(REPORT_OPEN_EVENT, onOpen)
  stopSpeaking()
})
</script>

<template>
  <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
    <div v-if="open" class="modal-mask" @click.self="close">
      <GlassCard :level="3" class="report-modal flex flex-col p-6">
        <div class="mb-4 flex items-center gap-3">
          <h3 class="m-0 flex-1 text-base font-semibold">
            AI 工作报告 · {{ range === 'day' ? '今日' : '本周' }}
          </h3>
          <span v-if="source" class="proj-chip">{{
            source === 'model' ? '模型生成' : '本地规则'
          }}</span>
          <div class="segmented">
            <button
              v-for="r in ['day', 'week'] as Range[]"
              :key="r"
              type="button"
              :class="{ active: range === r }"
              @click="switchRange(r)"
            >
              {{ r === 'day' ? '日报' : '周报' }}
            </button>
          </div>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="close">关闭</button>
        </div>

        <div class="report-body flex-1">
          <Skeleton v-if="loading" height="200px" />
          <div v-else class="flex flex-col gap-2">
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
        </div>

        <div class="mt-4 flex gap-3">
          <GlowButton class="flex-1" type="button" :loading="loading" @click="load">
            重新生成
          </GlowButton>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="copy">
            复制 Markdown
          </button>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="readAloud">朗读</button>
        </div>
      </GlassCard>
    </div>
  </Transition>
</template>
