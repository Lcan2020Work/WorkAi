<script setup lang="ts">
/**
 * 运营度量面板（M3-F）：自看评分卡 + 个人计数卡，挂在总览「本周脉搏」之下。
 *
 * 口径（知识库与度量 §七 / §3.5 / D-26 / TD-40）：
 * - 评分卡读 `/ranking` 即惰性重算**当周期**（快照派生、幂等 upsert）；「重算」按钮走
 *   `POST /ranking/recompute` 显式兜底——历史周期不随当日数据自刷新；
 * - `ranking.enabled=false` 时服务端不计算、不留快照，这里明示「已关闭」而不是显示 0 分；
 * - 计数卡是**终身口径**（view/download/share + Top 内容），与评分卡的周期窗口不同；
 * - 两者都是在线派生数据：不进离线队列（D-20 同纪律），离线整卡置灰。
 */
import { onMounted, ref, watch } from 'vue'

import { getKbStatsSummary, getRanking, recomputeRanking } from '@/api/metrics'
import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { DocumentStatsSummary, Ranking, RankingPeriod, RankingWeights } from '@/types/metrics'
import { prettyDateTime } from '@/utils/date'

type ScoreKey = keyof RankingWeights
interface ScoreRow {
  key: ScoreKey
  label: string
  color: string
  fact: (facts: Ranking['facts']) => string
}

const offline = useOfflineStore()
const toast = useToastStore()

const period = ref<RankingPeriod>('week')
const ranking = ref<Ranking | null>(null)
const stats = ref<DocumentStatsSummary | null>(null)
const rankingState = ref<'idle' | 'loading' | 'error'>('idle')
const statsState = ref<'idle' | 'loading' | 'error'>('idle')
const recomputing = ref(false)

const periodOptions: { value: RankingPeriod; label: string }[] = [
  { value: 'week', label: '本周' },
  { value: 'month', label: '本月' },
]

/** 分项顺序/配色与 §七 四项公式一一对应；facts 文案展开「这个分怎么来的」。 */
const SCORE_ROWS: ScoreRow[] = [
  {
    key: 'output',
    label: '产出',
    color: 'var(--accent)',
    fact: (f) => `定稿 ${f.finals ?? 0} · 完成 ${f.done ?? 0} · 文档 ${f.docs ?? 0}`,
  },
  {
    key: 'views',
    label: '传播',
    color: '#22d3ee',
    fact: (f) => `阅览 ${f.views ?? 0}`,
  },
  {
    key: 'share',
    label: '分享',
    color: '#f59e0b',
    fact: (f) => `分享 ${f.shares ?? 0} · 下载 ${f.downloads ?? 0}`,
  },
  {
    key: 'deposit',
    label: '沉淀',
    color: '#34d399',
    fact: (f) => `资料 ${f.materials ?? 0} · 经验 ${f.experiences ?? 0}`,
  },
]

function weightText(weights: RankingWeights | undefined): string {
  if (!weights) return '—'
  return `产出 ${weights.output} · 传播 ${weights.views} · 分享 ${weights.share} · 沉淀 ${weights.deposit}`
}

/* 读数竞态防护：切周期/离线恢复的重复请求只认最后一次（同 /experience 检索写法） */
let rankSeq = 0
let statsSeq = 0

async function loadRanking() {
  if (!offline.online) return
  const seq = ++rankSeq
  rankingState.value = 'loading'
  try {
    const data = await getRanking(period.value)
    if (seq !== rankSeq) return
    ranking.value = data
    rankingState.value = 'idle'
  } catch (err) {
    if (seq !== rankSeq) return
    rankingState.value = 'error'
    toast.pushError(err, '评分卡加载失败')
  }
}

async function loadStats() {
  if (!offline.online) return
  const seq = ++statsSeq
  statsState.value = 'loading'
  try {
    const data = await getKbStatsSummary()
    if (seq !== statsSeq) return
    stats.value = data
    statsState.value = 'idle'
  } catch (err) {
    if (seq !== statsSeq) return
    statsState.value = 'error'
    toast.pushError(err, '计数卡加载失败')
  }
}

async function onRecompute() {
  if (recomputing.value || !offline.online) return
  recomputing.value = true
  try {
    ranking.value = await recomputeRanking(period.value)
    rankingState.value = 'idle'
    toast.push('评分已重算', 'info')
  } catch (err) {
    toast.pushError(err, '重算失败')
  } finally {
    recomputing.value = false
  }
}

watch(period, () => void loadRanking())
watch(
  () => offline.online,
  (up) => {
    if (up) {
      void loadRanking()
      void loadStats()
    }
  },
)

onMounted(() => {
  void loadRanking()
  void loadStats()
})
</script>

<template>
  <GlassCard :level="2" class="p-5 growth-metrics">
    <header class="zone-head">
      <span class="zone-tick" aria-hidden="true"></span>
      <h3 class="zone-title">运营度量</h3>
      <span class="zone-meta">
        <template v-if="ranking?.enabled && ranking.period_start">
          {{ ranking.period_start }} ~ {{ ranking.period_end }}
        </template>
        <template v-else>自看评分 · 个人计数</template>
      </span>
    </header>

    <p v-if="!offline.online" class="metrics-offline">
      离线不可用：评分与计数是在线派生数据（不排队、不缓存）
    </p>

    <div class="metrics-grid">
      <!-- 左：自看评分卡（§七 四项归一化分 × 权重） -->
      <div class="metrics-rank">
        <div class="metrics-rank-head">
          <Segmented v-model="period" :options="periodOptions" />
          <button
            class="btn-glow btn-ghost btn-sm"
            type="button"
            :disabled="recomputing || !offline.online || ranking?.enabled === false"
            @click="onRecompute"
          >
            {{ recomputing ? '重算中…' : '重算' }}
          </button>
        </div>

        <p v-if="rankingState === 'loading' && !ranking" class="metrics-empty">加载中…</p>
        <p v-else-if="rankingState === 'error'" class="metrics-empty">评分卡暂不可用</p>
        <p v-else-if="ranking && !ranking.enabled" class="metrics-empty">
          评分卡已在设置中关闭（ranking.enabled = false）：不计算、不留快照
        </p>
        <template v-else-if="ranking">
          <div class="rank-total">
            <span class="rank-total-num">{{ ranking.total.toFixed(1) }}</span>
            <span class="rank-total-caption">总分 · 权重 {{ weightText(ranking.weights) }}</span>
          </div>
          <div class="rank-rows">
            <div v-for="row in SCORE_ROWS" :key="row.key" class="rank-row">
              <span class="rank-row-label">{{ row.label }}</span>
              <div class="rank-bar">
                <i
                  :style="{ width: `${ranking.scores[row.key] ?? 0}%`, background: row.color }"
                />
              </div>
              <span class="rank-row-score">{{ (ranking.scores[row.key] ?? 0).toFixed(0) }}</span>
              <span class="rank-row-fact">{{ row.fact(ranking.facts) }}</span>
            </div>
          </div>
          <p v-if="ranking.computed_at" class="rank-stamp">
            快照 {{ prettyDateTime(ranking.computed_at) }} · 读即重算当周期（TD-40）
          </p>
        </template>
      </div>

      <!-- 右：个人计数卡（终身口径，§3.5） -->
      <div class="metrics-counts">
        <div class="counts-head">
          个人计数卡
          <span class="counts-caption">终身口径</span>
        </div>
        <p v-if="statsState === 'loading' && !stats" class="metrics-empty">加载中…</p>
        <p v-else-if="statsState === 'error'" class="metrics-empty">计数卡暂不可用</p>
        <template v-else-if="stats">
          <div class="counts-grid">
            <div class="count-cell">
              <b>{{ stats.views }}</b>
              <span>阅览</span>
            </div>
            <div class="count-cell">
              <b>{{ stats.downloads }}</b>
              <span>下载</span>
            </div>
            <div class="count-cell">
              <b>{{ stats.shares }}</b>
              <span>分享</span>
            </div>
          </div>
          <div v-if="stats.top.length" class="top-list">
            <div v-for="(doc, i) in stats.top" :key="doc.id" class="top-row">
              <span class="top-rank">{{ i + 1 }}</span>
              <span class="top-title" :title="doc.title">{{ doc.title || '未命名' }}</span>
              <span class="top-views">{{ doc.views }} 阅</span>
              <span class="top-extra">{{ doc.downloads }} 下 · {{ doc.shares }} 享</span>
            </div>
          </div>
          <p v-else class="metrics-empty">
            还没有阅览数据：到 /kb 发布文档后，分享链接被访问才开始计数
          </p>
        </template>
      </div>
    </div>
  </GlassCard>
</template>

<style scoped>
.metrics-offline {
  margin: 0 0 12px;
  padding: 8px 12px;
  border-radius: 10px;
  background: rgb(245 158 11 / 0.12);
  color: #f59e0b;
  font-size: 12px;
}

.metrics-grid {
  display: grid;
  gap: 18px;
}

@media (min-width: 1024px) {
  .metrics-grid {
    grid-template-columns: 1.1fr 1fr;
  }
}

.metrics-rank-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.metrics-empty {
  margin: 8px 0;
  color: var(--text-muted);
  font-size: 12.5px;
}

.rank-total {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 14px;
}

.rank-total-num {
  font-size: 34px;
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.rank-total-caption {
  color: var(--text-muted);
  font-size: 11.5px;
}

.rank-rows {
  display: grid;
  gap: 10px;
}

.rank-row {
  display: grid;
  grid-template-columns: 36px 1fr 32px;
  grid-template-rows: auto auto;
  column-gap: 10px;
  row-gap: 3px;
  align-items: center;
}

.rank-row-label {
  font-size: 12.5px;
  font-weight: 600;
}

.rank-bar {
  height: 6px;
  border-radius: 999px;
  background: rgb(148 163 184 / 0.18);
  overflow: hidden;
}

.rank-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  transition: width 0.4s ease;
}

.rank-row-score {
  text-align: right;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.rank-row-fact {
  grid-column: 2 / 4;
  color: var(--text-muted);
  font-size: 11px;
}

.rank-stamp {
  margin: 12px 0 0;
  color: var(--text-muted);
  font-size: 11px;
}

.metrics-counts {
  border-top: 1px solid rgb(148 163 184 / 0.14);
  padding-top: 14px;
}

@media (min-width: 1024px) {
  .metrics-counts {
    border-top: none;
    border-left: 1px solid rgb(148 163 184 / 0.14);
    padding-top: 0;
    padding-left: 18px;
  }
}

.counts-head {
  margin-bottom: 10px;
  font-size: 13px;
  font-weight: 600;
}

.counts-caption {
  margin-left: 6px;
  color: var(--text-muted);
  font-size: 11px;
  font-weight: 400;
}

.counts-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  margin-bottom: 12px;
}

.count-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 10px 6px;
  border-radius: 10px;
  background: rgb(148 163 184 / 0.08);
}

.count-cell b {
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}

.count-cell span {
  color: var(--text-muted);
  font-size: 11px;
}

.top-list {
  display: grid;
  gap: 6px;
}

.top-row {
  display: grid;
  grid-template-columns: 16px 1fr auto auto;
  gap: 10px;
  align-items: center;
  font-size: 12px;
}

.top-rank {
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.top-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.top-views {
  font-variant-numeric: tabular-nums;
}

.top-extra {
  color: var(--text-muted);
  font-size: 11px;
  white-space: nowrap;
}
</style>