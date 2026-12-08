/**
 * 运营度量客户端（M3-F，对齐 `app/api/v1/routers/ranking.py` / `settings.py` / `knowledge.py`）。
 *
 * 三个约定：
 * 1. `GET /ranking` **读即重算**（当周期，幂等 upsert）；`POST /ranking/recompute`
 *    是显式兜底（TD-40：历史快照不随当日数据自刷新），前端按需替换本地读数。
 * 2. `PUT /settings/ranking` 需要 `settings:*`（仅 admin+）；单机 AUTH 关闭时
 *    本地虚拟用户是 super_admin，照常可用。
 * 3. 全部是在线读/命令接口：不进离线队列，离线由视图置灰（D-20 派生数据同纪律）。
 */
import client from './client'
import type { ApiEnvelope } from '@/types/api'
import type {
  DocumentStatsSummary,
  Ranking,
  RankingPeriod,
  RankingSettings,
  RankingSettingsPatch,
} from '@/types/metrics'

export function getRanking(period: RankingPeriod = 'week'): Promise<Ranking> {
  return client
    .get<ApiEnvelope<Ranking>>('/ranking', { params: { period } })
    .then((r) => r.data.data as Ranking)
}

/** 手动兜底重算（当前实现与 GET 同路径，独立端点留给 M6 周期作业）。 */
export function recomputeRanking(period: RankingPeriod = 'week'): Promise<Ranking> {
  return client
    .post<ApiEnvelope<Ranking>>('/ranking/recompute', null, { params: { period } })
    .then((r) => r.data.data as Ranking)
}

export function getRankingSettings(): Promise<RankingSettings> {
  return client
    .get<ApiEnvelope<RankingSettings>>('/settings/ranking')
    .then((r) => r.data.data as RankingSettings)
}

export function updateRankingSettings(patch: RankingSettingsPatch): Promise<RankingSettings> {
  return client
    .put<ApiEnvelope<RankingSettings>>('/settings/ranking', patch)
    .then((r) => r.data.data as RankingSettings)
}

/** 个人计数卡（终身口径）：我的阅览 / 下载 / 分享 + Top 内容。 */
export function getKbStatsSummary(): Promise<DocumentStatsSummary> {
  return client
    .get<ApiEnvelope<DocumentStatsSummary>>('/kb/stats/summary')
    .then((r) => r.data.data as DocumentStatsSummary)
}