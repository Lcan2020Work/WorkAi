import client from './client'
import type {
  DryRunResult,
  RulePayload,
  RuleUpdatePayload,
  WorkflowEvent,
  WorkflowRule,
} from '@/types/workflow'

export function listRules(): Promise<WorkflowRule[]> {
  return client.get<WorkflowRule[]>('/workflow/rules').then((r) => r.data)
}

export function createRule(payload: RulePayload): Promise<WorkflowRule> {
  return client.post<WorkflowRule>('/workflow/rules', payload).then((r) => r.data)
}

export function updateRule(id: number, payload: RuleUpdatePayload): Promise<WorkflowRule> {
  return client.patch<WorkflowRule>(`/workflow/rules/${id}`, payload).then((r) => r.data)
}

export function deleteRule(id: number): Promise<void> {
  return client.delete(`/workflow/rules/${id}`).then((r) => r.data)
}

/** 用现有记录试运行规则，不落库。logId 省略时取最新一条。 */
export function dryRunRule(rule: RulePayload, logId?: number): Promise<DryRunResult> {
  return client
    .post<DryRunResult>('/workflow/dry-run', { rule, log_id: logId ?? null })
    .then((r) => r.data)
}

export function listWorkflowEvents(limit = 50): Promise<WorkflowEvent[]> {
  return client.get<WorkflowEvent[]>('/workflow/events', { params: { limit } }).then((r) => r.data)
}

export function clearWorkflowEvents(): Promise<void> {
  return client.delete('/workflow/events').then((r) => r.data)
}
