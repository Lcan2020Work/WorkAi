import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type { ChatSource } from '@/types/chat'

/**
 * 报告生成客户端（M3-C，知识库与度量 §五 / 工作中心.md §八.1）。
 *
 * `POST /reports/generate` 是**命令型**端点：服务端聚合任务事实（与 /overview 卡片
 * 同款谓词）+ 同周期复盘摘录 → Markdown，不落库。与 `/reviews/generate` 同纪律：
 * 不进 offline 协议（离线排队只会产出一条必然失败的 failed），前端离线时置灰。
 */
export type ReportKind = 'day' | 'week' | 'month'

export interface ReportResult {
  markdown: string
  /** model = 大模型生成；mock = 本地规则拼装（与 /ai/* 同约定）。 */
  source: ChatSource
  kind: ReportKind
  period_start: string
  period_end: string
  /** 同周期是否已有复盘：false 时前端提示「去补复盘」，但报告本身可用。 */
  has_review: boolean
}

/** 生成报告；anchor 缺省 = 本地今天（按 kind 展开周期，可回放历史）。 */
export function generateReport(kind: ReportKind, anchor?: string): Promise<ReportResult> {
  return client
    .post<ApiEnvelope<ReportResult>>('/reports/generate', { kind, anchor: anchor ?? null })
    .then((r) => r.data.data as ReportResult)
}