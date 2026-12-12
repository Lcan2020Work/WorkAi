<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  clearWorkflowEvents,
  createRule,
  deleteRule,
  dryRunRule,
  listRules,
  listWorkflowEvents,
  updateRule,
} from '@/api/workflow'
import GlassCard from '@/components/ui/GlassCard.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import SigScope from '@/components/ui/SigScope.vue'
import { usePageKeys } from '@/composables/useCockpitKeys'
import { useViewMode } from '@/composables/useViewMode'
import { useOfflineStore } from '@/stores/offline'
import { useToastStore } from '@/stores/toast'
import type { HudSegment, ScopeItem } from '@/types/hud'
import type { LogType, Priority } from '@/types/log'
import { LOG_TYPES, PRIORITIES } from '@/types/log'
import type {
  ActionKind,
  DryRunResult,
  RuleAction,
  RuleConditions,
  RulePayload,
  TriggerType,
  WorkflowEvent,
  WorkflowRule,
} from '@/types/workflow'
import { ACTION_KINDS, ACTION_META, TRIGGERS, TRIGGER_META, isCreateTask } from '@/types/workflow'
import { LOG_TYPE_META, PRIORITY_META } from '@/utils/logMeta'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { prettyDateTime } from '@/utils/date'

const toast = useToastStore()
const { mode: viewMode } = useViewMode()
const isCockpit = computed(() => viewMode.value === 'cockpit')
const offline = useOfflineStore()

const rules = ref<WorkflowRule[]>([])
const events = ref<WorkflowEvent[]>([])
const editingId = ref<number | null>(null)
const saving = ref(false)
const dryResult = ref<DryRunResult | null>(null)

const form = reactive({
  name: '',
  trigger: 'task_created' as TriggerType,
  conditions: {
    status: '' as LogType | '',
    priority: '' as Priority | '',
    project_contains: '',
    title_contains: '',
    tag: '',
    min_spent_min: '',
  },
  actions: [{ kind: 'add_tag' as ActionKind, value: '', status: 'todo' as LogType }],
})

const activeCount = computed(() => rules.value.filter((r) => r.active).length)
const totalRuns = computed(() => rules.value.reduce((sum, r) => sum + (r.run_count || 0), 0))
const lastRun = computed(
  () =>
    rules.value
      .map((r) => r.last_run_at)
      .filter((v): v is string => Boolean(v))
      .sort()
      .pop() ?? '',
)

/* 八轮：仪表语言延伸——示波镜按触发器分布，blip 点击=预填新建规则触发器 */
const TRIGGER_TONES: ScopeItem['tone'][] = ['primary', 'success', 'warning', 'neutral', 'danger']
const scopeItems = computed<ScopeItem[]>(() =>
  TRIGGERS.map((t, i) => ({
    key: t,
    label: TRIGGER_META[t].label,
    tone: TRIGGER_TONES[i % TRIGGER_TONES.length],
    count: rules.value.filter((r) => r.trigger === t).length,
  })),
)

function onScopeSelect(key: string) {
  form.trigger = key as TriggerType
}

const linkOk = computed(() => offline.online && offline.backendUp !== false)
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  { key: 'rule', label: `RULE·${rules.value.length}`, title: '规则总数' },
  {
    key: 'act',
    label: `ACT·${activeCount.value}`,
    tone: activeCount.value ? 'ok' : undefined,
    title: '启用中规则数',
  },
  { key: 'run', label: `RUN·${totalRuns.value}`, title: '累计触发次数' },
  {
    key: 'evt',
    label: `EVT·${events.value.length}`,
    action: true,
    title: '点击刷新运行历史',
  },
  {
    key: 'outbox',
    label: `OUTBOX·${offline.pending}`,
    tone: offline.pending ? 'warn' : undefined,
    action: true,
    title: '打开同步面板',
  },
])

function onSysSelect(key: string) {
  if (key === 'link') {
    void offline.flush(true).then(() => offline.refreshState())
  } else if (key === 'evt') {
    void refresh()
  } else if (key === 'outbox') {
    window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
  }
}

/* 十轮：页级键盘操控（cockpit）：N 新建规则表单、R 刷新规则与历史 */
usePageKeys({
  n: () => {
    resetForm()
    toast.push('新建规则表单已就绪 · N', 'info')
  },
  r: () => {
    void refresh()
  },
})

function triggerLabel(trigger: TriggerType | string): string {
  return TRIGGER_META[trigger as TriggerType]?.label ?? trigger
}

/** 条件摘要：全部留空时显示「无条件」。 */
function condText(rule: WorkflowRule): string {
  const c = rule.conditions || {}
  const parts: string[] = []
  if (c.status) parts.push(`状态=${LOG_TYPE_META[c.status]?.label ?? c.status}`)
  if (c.priority) parts.push(`优先级=${PRIORITY_META[c.priority]?.label ?? c.priority}`)
  if (c.title_contains) parts.push(`标题含「${c.title_contains}」`)
  if (c.project_contains) parts.push(`项目含「${c.project_contains}」`)
  if (c.tag) parts.push(`标签=${c.tag}`)
  if (c.min_spent_min) parts.push(`专注≥${c.min_spent_min}m`)
  return parts.length ? parts.join(' · ') : '无条件（全部任务）'
}

function actionText(action: RuleAction): string {
  const label = ACTION_META[action.kind]?.label ?? action.kind
  const value = action.title || action.value || ''
  return value ? `${label} → ${value}` : label
}

function actionsText(rule: WorkflowRule): string {
  return (rule.actions || []).map(actionText).join('；') || '（无动作）'
}

function resetForm() {
  editingId.value = null
  dryResult.value = null
  form.name = ''
  form.trigger = 'task_created'
  form.conditions = {
    status: '',
    priority: '',
    project_contains: '',
    title_contains: '',
    tag: '',
    min_spent_min: '',
  }
  form.actions = [{ kind: 'add_tag', value: '', status: 'todo' }]
}

function startEdit(rule: WorkflowRule) {
  editingId.value = rule.id
  dryResult.value = null
  form.name = rule.name
  form.trigger = (rule.trigger as TriggerType) ?? 'task_created'
  const c = rule.conditions || {}
  form.conditions = {
    status: c.status ?? '',
    priority: c.priority ?? '',
    project_contains: c.project_contains ?? '',
    title_contains: c.title_contains ?? '',
    tag: c.tag ?? '',
    min_spent_min: c.min_spent_min ? String(c.min_spent_min) : '',
  }
  form.actions = (rule.actions || []).length
    ? (rule.actions || []).map((a) => ({
        kind: a.kind,
        value: a.title || a.value || '',
        status: (a.status as LogType) ?? 'todo',
      }))
    : [{ kind: 'add_tag', value: '', status: 'todo' }]
}

function addAction() {
  form.actions.push({ kind: 'notify', value: '', status: 'todo' })
}

function removeAction(index: number) {
  form.actions.splice(index, 1)
}

function actionValid(action: { kind: ActionKind; value: string }): boolean {
  if (action.kind === 'notify') return true
  return Boolean(action.value.trim())
}

/** 收集表单为提交载荷；校验不通过时提示并返回 null。 */
function buildPayload(): RulePayload | null {
  const name = form.name.trim()
  if (!name) {
    toast.push('请填写规则名称', 'danger')
    return null
  }
  const actions = form.actions.filter(actionValid).map((a) => {
    const value = a.value.trim()
    return isCreateTask(a.kind)
      ? { kind: a.kind, title: value, status: a.status }
      : { kind: a.kind, value }
  })
  if (!actions.length) {
    toast.push('至少需要一个有效动作（提醒以外的动作要填取值）', 'danger')
    return null
  }
  const conditions: RuleConditions = {}
  const c = form.conditions
  if (c.status) conditions.status = c.status
  if (c.priority) conditions.priority = c.priority
  if (c.title_contains.trim()) conditions.title_contains = c.title_contains.trim()
  if (c.project_contains.trim()) conditions.project_contains = c.project_contains.trim()
  if (c.tag.trim()) conditions.tag = c.tag.trim()
  const minutes = Number(c.min_spent_min)
  if (c.min_spent_min && Number.isFinite(minutes) && minutes > 0)
    conditions.min_spent_min = minutes
  return { name, trigger: form.trigger, conditions, actions }
}

async function refresh() {
  try {
    const [ruleList, eventList] = await Promise.all([listRules(), listWorkflowEvents()])
    rules.value = ruleList
    events.value = eventList
  } catch (err) {
    toast.pushError(err, '加载自动化配置失败')
  }
}

async function onSave() {
  const payload = buildPayload()
  if (!payload) return
  saving.value = true
  try {
    if (editingId.value) {
      await updateRule(editingId.value, payload)
      toast.push('规则已更新')
    } else {
      await createRule(payload)
      toast.push('规则已创建，命中即自动执行')
    }
    resetForm()
    await refresh()
  } catch (err) {
    toast.pushError(err, '保存失败')
  } finally {
    saving.value = false
  }
}

async function onDryRun() {
  const payload = buildPayload()
  if (!payload) return
  try {
    dryResult.value = await dryRunRule(payload)
    if (!dryResult.value.matched) toast.push('试运行未命中样本任务', 'info')
  } catch (err) {
    toast.pushError(err, '试运行失败')
  }
}

async function onToggle(rule: WorkflowRule) {
  try {
    await updateRule(rule.id, { active: !rule.active })
    toast.push(rule.active ? '规则已停用' : '规则已启用', 'info')
    await refresh()
  } catch (err) {
    toast.pushError(err, '操作失败')
  }
}

async function onDelete(rule: WorkflowRule) {
  if (!window.confirm(`删除规则「${rule.name}」？运行历史会一并清除。`)) return
  try {
    await deleteRule(rule.id)
    if (editingId.value === rule.id) resetForm()
    toast.push('规则已删除', 'info')
    await refresh()
  } catch (err) {
    toast.pushError(err, '删除失败')
  }
}

async function onClearEvents() {
  try {
    await clearWorkflowEvents()
    events.value = []
    toast.push('运行历史已清空', 'info')
  } catch (err) {
    toast.pushError(err, '清空失败')
  }
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <div class="flex flex-col gap-6">
    <div v-if="isCockpit" class="page-hud">
      <SigScope :items="scopeItems" label="WF·SCOPE" @select="onScopeSelect" />
      <HudSysbar :segments="sysSegments" @select="onSysSelect" />
    </div>

    <GlassCard :level="2" class="stagger-in p-5">
      <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div class="auto-stat">
          <span class="stat-label">规则总数</span>
          <span class="stat-value">{{ rules.length }}</span>
        </div>
        <div class="auto-stat">
          <span class="stat-label">启用中</span>
          <span class="stat-value">{{ activeCount }}</span>
        </div>
        <div class="auto-stat">
          <span class="stat-label">累计触发</span>
          <span class="stat-value">{{ totalRuns }}</span>
        </div>
        <div class="auto-stat">
          <span class="stat-label">最近运行</span>
          <span class="auto-last">{{ lastRun ? prettyDateTime(lastRun) : '尚未运行' }}</span>
        </div>
      </div>
    </GlassCard>

    <div class="grid gap-6 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <GlassCard :level="2" class="stagger-in p-6" style="--i: 1">
        <div class="mb-3 flex items-center justify-between gap-3">
          <h3 class="m-0 text-base font-semibold">
            {{ editingId ? `编辑规则 #${editingId}` : '新建自动化规则' }}
          </h3>
          <button
            v-if="editingId"
            class="btn-glow btn-ghost btn-sm"
            type="button"
            @click="resetForm"
          >
            取消编辑
          </button>
        </div>
        <p class="settings-desc">
          触发器 → 条件（AND）→ 动作。命中后由后端立即执行，并写入运行历史。
        </p>

        <div class="mb-4">
          <label class="field-label" for="rule-name">规则名称</label>
          <input
            id="rule-name"
            v-model="form.name"
            class="field-input"
            placeholder="例如：bug 工单自动打标"
          />
        </div>

        <div class="mb-4">
          <label class="field-label" for="rule-trigger">触发器</label>
          <select id="rule-trigger" v-model="form.trigger" class="field-input">
            <option v-for="t in TRIGGERS" :key="t" :value="t">
              {{ TRIGGER_META[t].icon }} {{ TRIGGER_META[t].label }}
            </option>
          </select>
        </div>

        <div class="field-label">条件（留空不限制，多条为 AND）</div>
        <div class="mb-4 grid gap-3 sm:grid-cols-2">
          <div>
            <label class="field-label" for="cond-status">状态</label>
            <select id="cond-status" v-model="form.conditions.status" class="field-input">
              <option value="">不限</option>
              <option v-for="t in LOG_TYPES" :key="t" :value="t">
                {{ LOG_TYPE_META[t].label }}
              </option>
            </select>
          </div>
          <div>
            <label class="field-label" for="cond-priority">优先级</label>
            <select id="cond-priority" v-model="form.conditions.priority" class="field-input">
              <option value="">不限</option>
              <option v-for="p in PRIORITIES" :key="p" :value="p">
                {{ PRIORITY_META[p].label }}
              </option>
            </select>
          </div>
          <div>
            <label class="field-label" for="cond-title">标题包含</label>
            <input
              id="cond-title"
              v-model="form.conditions.title_contains"
              class="field-input"
              placeholder="例如：bug"
            />
          </div>
          <div>
            <label class="field-label" for="cond-project">项目包含</label>
            <input
              id="cond-project"
              v-model="form.conditions.project_contains"
              class="field-input"
              placeholder="例如：WorkAi"
            />
          </div>
          <div>
            <label class="field-label" for="cond-tag">含标签</label>
            <input
              id="cond-tag"
              v-model="form.conditions.tag"
              class="field-input"
              placeholder="例如：复盘"
            />
          </div>
          <div>
            <label class="field-label" for="cond-min">专注不少于（分钟）</label>
            <input
              id="cond-min"
              v-model="form.conditions.min_spent_min"
              class="field-input"
              type="number"
              min="0"
              placeholder="不限"
            />
          </div>
        </div>

        <div class="mb-2 flex items-center justify-between gap-3">
          <span class="field-label m-0">动作（按顺序执行）</span>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="addAction">
            ＋ 添加动作
          </button>
        </div>
        <div class="mb-4 flex flex-col gap-2">
          <div v-for="(a, i) in form.actions" :key="i" class="action-row">
            <select
              v-model="a.kind"
              class="field-input action-kind"
              :aria-label="`动作 ${i + 1} 类型`"
            >
              <option v-for="k in ACTION_KINDS" :key="k" :value="k">
                {{ ACTION_META[k].icon }} {{ ACTION_META[k].label }}
              </option>
            </select>
            <input
              v-model="a.value"
              class="field-input min-w-0 flex-1"
              :placeholder="ACTION_META[a.kind].valueHint"
              :aria-label="`动作 ${i + 1} 取值`"
            />
            <select
              v-if="isCreateTask(a.kind)"
              v-model="a.status"
              class="field-input action-type"
              aria-label="新任务状态"
            >
              <option v-for="t in LOG_TYPES" :key="t" :value="t">
                {{ LOG_TYPE_META[t].label }}
              </option>
            </select>
            <button
              class="btn-glow btn-ghost btn-sm log-delete"
              type="button"
              @click="removeAction(i)"
            >
              删除
            </button>
          </div>
          <div v-if="!form.actions.length" class="empty-state">
            <p class="m-0">还没有动作，点「添加动作」</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <button class="btn-glow btn-sm tpl-add" type="button" :disabled="saving" @click="onSave">
            {{ editingId ? '保存修改' : '创建规则' }}
          </button>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="onDryRun">
            试运行（不落库）
          </button>
        </div>

        <div v-if="dryResult" :class="['dry-box', dryResult.matched ? 'dry-ok' : 'dry-no']">
          <div class="text-sm font-semibold">
            {{ dryResult.matched ? '✓ 命中样本任务' : '○ 未命中样本任务' }}
          </div>
          <div v-if="dryResult.sample_task_title" class="text-xs">
            样本 #{{ dryResult.sample_task_id }} · {{ dryResult.sample_task_title }}
          </div>
          <ul v-if="dryResult.actions.length" class="m-0 pl-4 text-xs">
            <li v-for="(text, i) in dryResult.actions" :key="i">{{ text }}</li>
          </ul>
          <div v-if="dryResult.reason" class="text-xs">{{ dryResult.reason }}</div>
        </div>
      </GlassCard>

      <div class="flex flex-col gap-6">
        <GlassCard :level="2" class="stagger-in p-6" style="--i: 2">
          <div class="mb-3 flex items-center justify-between gap-3">
            <h3 class="m-0 text-base font-semibold">规则列表</h3>
            <button class="btn-glow btn-ghost btn-sm" type="button" @click="refresh">⟳ 刷新</button>
          </div>
          <div v-if="rules.length" class="flex flex-col gap-2">
            <div v-for="r in rules" :key="r.id" class="rule-row">
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="truncate text-sm font-semibold">{{ r.name }}</span>
                  <span :class="['status-badge', r.active ? 'tone-emerald' : 'tone-slate']">
                    {{ r.active ? '启用中' : '已停用' }}
                  </span>
                </div>
                <div class="rule-meta">{{ triggerLabel(r.trigger) }} · {{ condText(r) }}</div>
                <div class="rule-meta">动作：{{ actionsText(r) }}</div>
                <div class="rule-meta">
                  已触发 {{ r.run_count }} 次{{
                    r.last_run_at ? ` · 最近 ${prettyDateTime(r.last_run_at)}` : ''
                  }}
                </div>
              </div>
              <div class="flex shrink-0 flex-col gap-1">
                <button class="btn-glow btn-ghost btn-sm" type="button" @click="startEdit(r)">
                  编辑
                </button>
                <button class="btn-glow btn-ghost btn-sm" type="button" @click="onToggle(r)">
                  {{ r.active ? '停用' : '启用' }}
                </button>
                <button
                  class="btn-glow btn-ghost btn-sm log-delete"
                  type="button"
                  @click="onDelete(r)"
                >
                  删除
                </button>
              </div>
            </div>
          </div>
          <div v-else class="empty-state">
            <p class="m-0">还没有自动化规则，在左侧创建第一条</p>
          </div>
        </GlassCard>

        <GlassCard :level="2" class="stagger-in p-6" style="--i: 3">
          <div class="mb-3 flex items-center justify-between gap-3">
            <h3 class="m-0 text-base font-semibold">运行历史</h3>
            <div class="flex gap-2">
              <button class="btn-glow btn-ghost btn-sm" type="button" @click="refresh">
                ⟳ 刷新
              </button>
              <button
                v-if="events.length"
                class="btn-glow btn-ghost btn-sm log-delete"
                type="button"
                @click="onClearEvents"
              >
                清空
              </button>
            </div>
          </div>
          <div v-if="events.length" class="event-list">
            <div v-for="e in events" :key="e.id" class="event-row">
              <span class="event-dot" aria-hidden="true"></span>
              <span class="min-w-0 flex-1">{{ e.message }}</span>
              <span class="event-time">{{ prettyDateTime(e.created_at) }}</span>
            </div>
          </div>
          <div v-else class="empty-state">
            <p class="m-0">暂无运行记录，规则命中后会显示在这里</p>
          </div>
        </GlassCard>
      </div>
    </div>
  </div>
</template>
