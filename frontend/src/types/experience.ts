/**
 * 经验素材类型（M3-E，知识库与度量 §三.5，对齐 `app/modules/growth/schemas.py`）。
 *
 * 四个会咬人的点：
 * 1. **kind 创建后不可改**（D-22 同口径）：换类 = 新建 + 归档旧行，PATCH 带 kind
 *    会被服务端 422 EXPERIENCE_KIND_IMMUTABLE——界面不提供「改类型」入口。
 * 2. **tags 是字符串数组**（TD-36 起与任务域并轨：Tag 关联表；逗号串输入只存在于
 *    表单层，服务端按 EXISTS 子查询匹配）。
 * 3. **source/source_ref 是回链**：从复盘 / 资料一键转存时写 `review:{id}` /
 *    `material:{id}`；`source_ref` 创建后不可改（仓储白名单不含它）。
 * 4. **进离线协议**（与 documents 不同）：/experience 与 /experience/{id} 的
 *    create/update/delete 可入队，联网后由 `_dispatch_experience` 补传。
 */

export const EXPERIENCE_KINDS = ['pitfall', 'trick', 'script', 'template', 'case'] as const
export type ExperienceKind = (typeof EXPERIENCE_KINDS)[number]
export type ExperienceStatus = 'active' | 'archived'
export type ExperienceSource = 'manual' | 'review' | 'material'

export interface ExperienceKindMeta {
  key: ExperienceKind
  label: string
  /** status-badge 的 tone 后缀（tone-rose 等，见 styles/index.css）。 */
  tone: string
  hint: string
}

/** 五类素材：顺序即筛选条顺序。 */
export const EXPERIENCE_KIND_META: ExperienceKindMeta[] = [
  { key: 'pitfall', label: '踩坑', tone: 'rose', hint: '哪个坑、代价多大、下次怎么躲' },
  { key: 'trick', label: '技巧', tone: 'cyan', hint: '更快 / 更省事的做法与前提' },
  { key: 'script', label: '话术', tone: 'amber', hint: '沟通模板：对象、场景、措辞' },
  { key: 'template', label: '模板', tone: 'emerald', hint: '可直接复用的结构与清单' },
  { key: 'case', label: '案例', tone: 'slate', hint: '完整经过 + 结论，可被引用' },
]

export const EXPERIENCE_KIND_LABELS: Record<ExperienceKind, string> = Object.fromEntries(
  EXPERIENCE_KIND_META.map((m) => [m.key, m.label]),
) as Record<ExperienceKind, string>

export const EXPERIENCE_SOURCE_LABELS: Record<ExperienceSource, string> = {
  manual: '手动',
  review: '复盘转存',
  material: '资料转存',
}

export interface Experience {
  id: number
  owner_id: number | null
  kind: ExperienceKind
  title: string
  body: string
  tags: string[]
  source: ExperienceSource
  source_ref: string | null
  status: ExperienceStatus
  created_at: string | null
  updated_at: string | null
  version: number
}

/** POST /experience：kind 只能在创建时选定；source 缺省 manual。 */
export interface ExperienceCreatePayload {
  kind: ExperienceKind
  title: string
  body?: string
  tags?: string[]
  source?: ExperienceSource
  source_ref?: string | null
  status?: ExperienceStatus
}

/** PATCH /experience/{id}：没有 kind / source_ref（前者不可改，后者仅创建时回填）。 */
export interface ExperiencePatchPayload {
  title?: string
  body?: string
  /** [] = 清空；缺省 = 不动（与任务域同语义）。 */
  tags?: string[]
  status?: ExperienceStatus
  base_version?: number
}