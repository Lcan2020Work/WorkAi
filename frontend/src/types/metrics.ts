/**
 * 运营度量类型（M3-F，对齐 `app/modules/growth/schemas.py` 的 Ranking* / DocumentStat*）。
 *
 * 三个口径提醒：
 * 1. `GET /ranking` 的结果是**派生快照**：读取即惰性重算当周期并 upsert（TD-40），
 *    `computed_at` 是最近一次重算时刻；历史周期只有显式重算才会变。
 * 2. `enabled=false` 时服务端不计算、不落快照，只回开关与权重（scores / facts 为空）。
 * 3. 个人计数卡是**终身口径**（document_stats 汇总），与评分卡的周期窗口不是一回事。
 */

export type RankingPeriod = 'week' | 'month'

/** 四项权重（合计必须 100，§3.6 / D-26；快照存 weights 留痕）。 */
export interface RankingWeights {
  output: number
  views: number
  share: number
  deposit: number
}

/** 评分卡的原始事实（「这个分怎么来的」，§七 公示口径的输入项）。 */
export interface RankingFacts {
  finals: number
  done: number
  docs: number
  views: number
  downloads: number
  shares: number
  materials: number
  experiences: number
}

export interface Ranking {
  enabled: boolean
  period: RankingPeriod
  /** 本周期起止（本地日历日 YYYY-MM-DD）；关闭时可能为 null。 */
  period_start: string | null
  period_end: string | null
  /** 分项 0-100 归一化分；enabled=false 时为空对象。 */
  scores: Partial<RankingWeights>
  weights: RankingWeights
  total: number
  facts: Partial<RankingFacts>
  computed_at: string | null
}

export interface RankingSettings {
  enabled: boolean
  weights: RankingWeights
  /** 出厂默认权重（设置页「恢复默认」用）。 */
  defaults: RankingWeights
}

export interface RankingSettingsPatch {
  enabled?: boolean
  weights?: RankingWeights
}

export interface DocumentStatTop {
  id: number
  title: string
  views: number
  downloads: number
  shares: number
}

/** 个人计数卡：终身阅览 / 下载 / 分享 + Top 内容（按阅览降序）。 */
export interface DocumentStatsSummary {
  views: number
  downloads: number
  shares: number
  top: DocumentStatTop[]
}