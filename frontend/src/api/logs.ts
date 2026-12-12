/**
 * legacy 接口客户端：B5（D-10）后只剩重复任务模板五函数（/templates）。
 * task 实体的读写/stats/计时/子任务函数已全部退役（切 api/tasks.ts）；
 * 模板物化已直建 tasks（TD-32：bridge 退役），templates 表是独立的配置面。
 * 注意：本文件返回是**裸数组/裸对象**（无 {data,meta} 信封），与 api/tasks 不同。
 */
import client from './client'
import type { Template, TemplateCreatePayload } from '@/types/log'

// ---------- 重复任务模板 ----------
export function listTemplates(): Promise<Template[]> {
  return client.get<Template[]>('/templates').then((r) => r.data)
}

export function createTemplate(payload: TemplateCreatePayload): Promise<Template> {
  return client.post<Template>('/templates', payload).then((r) => r.data)
}

export function updateTemplate(
  id: number,
  payload: { active?: boolean; title?: string; recur?: 'daily' | 'weekly' },
): Promise<Template> {
  return client.patch<Template>(`/templates/${id}`, payload).then((r) => r.data)
}

export function deleteTemplate(id: number): Promise<void> {
  return client.delete(`/templates/${id}`).then((r) => r.data)
}

export function runTemplates(): Promise<{ created: number }> {
  return client.post<{ created: number }>('/templates/run').then((r) => r.data)
}
