/**
 * 标签数组兼容层（TD-36：材料 / 文档 / 经验素材三域并轨到 Tag 关联表）。
 *
 * 服务端口径已统一为 `string[]`；本文件只保留两件事：
 * 1. 表单仍是逗号串输入（交互不变），提交时 `inputToTags` 拆数组；
 * 2. 旧缓存 / 旧变更流里的逗号串（TD-36 前的历史形态）用 `normalizeTags` 兜底。
 * 最终清洗（去重 / 截断 40 字符 / 上限 12 个）在服务端 repo 层唯一实现，前端不重复。
 */

/** 任意来源（数组 / 逗号串 / null）→ 干净的标签数组。 */
export function normalizeTags(value: unknown): string[] {
  const list = Array.isArray(value) ? value : typeof value === 'string' ? value.split(',') : []
  return list.map((item) => String(item).trim()).filter((item) => item.length > 0)
}

/** 实体标签 → 表单输入框（逗号串）。 */
export function tagsToInput(value: unknown): string {
  return normalizeTags(value).join(', ')
}

/** 表单输入框（逗号串）→ 提交用标签数组；空输入 = []（PATCH 语义：清空）。 */
export function inputToTags(value: string): string[] {
  return normalizeTags(value)
}