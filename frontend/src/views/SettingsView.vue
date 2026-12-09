<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import HudSysbar from '@/components/ui/HudSysbar.vue'
import Segmented from '@/components/ui/Segmented.vue'
import SigScope from '@/components/ui/SigScope.vue'
import { useTheme } from '@/composables/useTheme'
import { useViewMode } from '@/composables/useViewMode'
import {
  listTemplates,
  createTemplate,
  updateTemplate,
  deleteTemplate,
  runTemplates,
} from '@/api/logs'
import { getRankingSettings, updateRankingSettings } from '@/api/metrics'
import { getAiProvider, getNotifySchedule, updateNotifySchedule } from '@/api/me'
import { useAuthStore } from '@/stores/auth'
import { useOfflineStore } from '@/stores/offline'
import { useOverviewStore } from '@/stores/overview'
import { useTaskStore } from '@/stores/task'
import { useToastStore } from '@/stores/toast'
import type { HudSegment, ScopeItem } from '@/types/hud'
import { cardData } from '@/types/overview'
import type { ThemeMode } from '@/stores/theme'
import type { ViewMode } from '@/stores/viewMode'
import type { RankingWeights } from '@/types/metrics'
import type { AiProvider, NotifySchedule } from '@/types/me'
import type { LogType, Recur, Template } from '@/types/log'
import { LOG_TYPES } from '@/types/log'
import { LOG_TYPE_META } from '@/utils/logMeta'
import { SYNC_OPEN_EVENT } from '@/utils/fx'
import { getFxTierSetting, setFxTier, type FxTierSetting } from '@/utils/motion'
import {
  getSoundTuning,
  getVolumeLevel,
  playSound,
  setSoundTuning,
  setVolumeLevel,
  SOUND_EVENT,
  type TuneDir,
  volumeLabel,
  type VolumeLevel,
} from '@/utils/sound'

const { theme, setTheme } = useTheme()
const { mode, setMode } = useViewMode()
// B5（D-10）：log store/useLogs 退役。模板 CRUD/run 直连 api/logs（保留 /templates）；
// 「今日任务」读数切 /overview status_counts（tasks 口径，不可用显「—」不拿 0 顶替）。
const templates = ref<Template[]>([])
async function refreshTemplates() {
  templates.value = await listTemplates()
}
const ov = useOverviewStore()
const taskStore = useTaskStore()
const todayTotal = computed(() => cardData(ov.statusCounts ?? undefined)?.today.total ?? null)
const toast = useToastStore()
const offline = useOfflineStore()
const auth = useAuthStore()
const isCockpit = computed(() => mode.value === 'cockpit')

/* 八轮：模板中心仪表语言——示波镜按默认状态分布，blip 点击=预填新建模板状态 */
const TPL_TONES: Record<LogType, ScopeItem['tone']> = {
  done: 'success',
  doing: 'primary',
  todo: 'warning',
  blocked: 'danger',
  note: 'neutral',
}
const scopeItems = computed<ScopeItem[]>(() =>
  LOG_TYPES.map((t) => ({
    key: t,
    label: LOG_TYPE_META[t].label,
    tone: TPL_TONES[t],
    count: templates.value.filter((x) => x.type === t).length,
  })),
)

function onScopeSelect(key: string) {
  tplType.value = key as LogType
}

const linkOk = computed(() => offline.online && offline.backendUp !== false)
const tplActive = computed(() => templates.value.filter((t) => t.active).length)
const sysSegments = computed<HudSegment[]>(() => [
  {
    key: 'link',
    label: `LINK·${linkOk.value ? 'OK' : 'DOWN'}`,
    tone: linkOk.value ? 'ok' : 'bad',
    beacon: !linkOk.value,
    action: true,
    title: '点击立即同步',
  },
  { key: 'tpl', label: `TPL·${templates.value.length}`, title: '模板总数' },
  {
    key: 'act',
    label: `ACT·${tplActive.value}`,
    tone: tplActive.value ? 'ok' : undefined,
    title: '启用中模板数',
  },
  { key: 'gen', label: 'GEN·RUN', action: true, title: '点击立即生成今日重复任务' },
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
  } else if (key === 'gen') {
    void onRun()
  } else if (key === 'outbox') {
    window.dispatchEvent(new CustomEvent(SYNC_OPEN_EVENT))
  }
}

onMounted(() => {
  void ov.refresh()
  void refreshTemplates().catch(() => undefined)
  void refreshRanking()
  void refreshAiProvider()
  void refreshNotify()
  window.addEventListener(SOUND_EVENT, onSoundSync)
})

onBeforeUnmount(() => window.removeEventListener(SOUND_EVENT, onSoundSync))

const themeOptions: { value: ThemeMode; label: string }[] = [
  { value: 'dark', label: '暗色（主视觉）' },
  { value: 'light', label: '亮色' },
]

/* 显示模式：驾驶舱 HUD 为默认主视觉，标准模式保留原玻璃风格 */
const modeOptions: { value: ViewMode; label: string }[] = [
  { value: 'cockpit', label: '驾驶舱（HUD）' },
  { value: 'normal', label: '标准' },
]

/* 特效等级：自动按设备性能/系统减弱动效判级，手动覆盖存 localStorage */
const fxSetting = ref<FxTierSetting>(getFxTierSetting())
const fxOptions: { value: FxTierSetting; label: string }[] = [
  { value: 'auto', label: '自动' },
  { value: 'full', label: '全特效' },
  { value: 'lite', label: '轻量' },
  { value: 'off', label: '关闭' },
]

function onFxChange(v: FxTierSetting) {
  fxSetting.value = v
  setFxTier(v)
  toast.push('特效等级已切换：背景即时生效，其余特效下次进入页面生效', 'info')
}

/* 十一轮：驾驶舱音效——音量四档 + 音高/音色微调（与 M 键 / SND 灯段同源） */
const soundLevel = ref(String(getVolumeLevel()))
const tuning = ref(getSoundTuning())
/* 档位标签直接由 volumeLabel 生成——与 M 键 toast / SND 灯段真同源，口径改动不漂移 */
const soundLevelOptions: { value: string; label: string }[] = ([0, 1, 2, 3] as VolumeLevel[]).map(
  (lv) => ({ value: String(lv), label: volumeLabel(lv) }),
)
const pitchOptions: { value: string; label: string }[] = [
  { value: '-1', label: '低沉' },
  { value: '0', label: '标准' },
  { value: '1', label: '明亮' },
]
const toneOptions: { value: string; label: string }[] = [
  { value: '-1', label: '暖' },
  { value: '0', label: '标准' },
  { value: '1', label: '亮' },
]

function onSoundSync() {
  soundLevel.value = String(getVolumeLevel())
  tuning.value = getSoundTuning()
}

function onSoundLevel(v: string) {
  const level = Number(v) as VolumeLevel
  setVolumeLevel(level)
  soundLevel.value = v
  if (level > 0) playSound('confirm')
}

function onPitchChange(v: string) {
  setSoundTuning({ pitch: Number(v) as TuneDir })
  onSoundSync()
  playSound('confirm')
}

function onToneChange(v: string) {
  setSoundTuning({ tone: Number(v) as TuneDir })
  onSoundSync()
  playSound('confirm')
}

/* 十二轮（M3-F）：排名与评分配置（§3.6 / §七）——写需 settings:*（仅 admin+；单机 AUTH 关闭时为 super_admin）。
 * 本地区块只负责「收集 + 前端预校合计 100」，公式口径与服务端 metrics_service 同源。 */
const rankEnabledChoice = ref<'on' | 'off'>('on')
const rankEnabledOptions: { value: 'on' | 'off'; label: string }[] = [
  { value: 'on', label: '启用' },
  { value: 'off', label: '停用' },
]
const rankWeights = ref<RankingWeights | null>(null)
const rankDefaults = ref<RankingWeights | null>(null)
const rankSaving = ref(false)

const RANK_WEIGHT_FIELDS: { key: keyof RankingWeights; label: string; hint: string }[] = [
  { key: 'output', label: '产出', hint: '定稿×20 + 完成×2 + 文档×5' },
  { key: 'views', label: '传播', hint: '阅览×5' },
  { key: 'share', label: '分享', hint: '(分享+下载)×20' },
  { key: 'deposit', label: '沉淀', hint: '(资料+经验)×10' },
]

/** 收敛输入框脏值：空/越界 → 0-100 整数（服务端 normalize_weights 同口径兜底）。 */
function cleanWeights(): RankingWeights | null {
  if (!rankWeights.value) return null
  const out = { ...rankWeights.value }
  for (const key of Object.keys(out) as (keyof RankingWeights)[]) {
    const n = Math.round(Number(out[key]) || 0)
    out[key] = Math.max(0, Math.min(100, n))
  }
  return out
}

const rankWeightSum = computed(() => {
  const cleaned = cleanWeights()
  return cleaned ? Object.values(cleaned).reduce((a, b) => a + b, 0) : 0
})

async function refreshRanking() {
  try {
    const data = await getRankingSettings()
    rankEnabledChoice.value = data.enabled ? 'on' : 'off'
    rankWeights.value = { ...data.weights }
    rankDefaults.value = { ...data.defaults }
  } catch {
    // 读失败保持未加载态：区块显示只读提示，不伪造默认值
  }
}

function onResetWeights() {
  if (rankDefaults.value) rankWeights.value = { ...rankDefaults.value }
}

async function onSaveRanking() {
  const weights = cleanWeights()
  if (!weights || rankSaving.value || !offline.online) return
  if (Object.values(weights).reduce((a, b) => a + b, 0) !== 100) {
    toast.push('四项权重合计必须为 100', 'warning')
    return
  }
  rankSaving.value = true
  try {
    const data = await updateRankingSettings({
      enabled: rankEnabledChoice.value === 'on',
      weights,
    })
    rankEnabledChoice.value = data.enabled ? 'on' : 'off'
    rankWeights.value = { ...data.weights }
    toast.push('排名配置已保存：下次读取评分卡时按新权重计算', 'info')
  } catch (err) {
    toast.pushError(err, '排名配置保存失败（写配置需 settings:* 权限）')
  } finally {
    rankSaving.value = false
  }
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

/* 十三轮（M4b-E）：AI provider 只读掩码（settings:read）+ 提醒时段（GET settings:read /
 * PUT settings:*）——provider 真值在 .env，网页不写 key（D-18）；时段与 jobs.run_due
 * 同源（app/services/notify_schedule.py），保存后 keeper 下一轮即生效。 */
/* M4b-F 走查补充：按权限点预防性渲染——settings:read / settings:* 仅 admin+（ROLE_PERMISSIONS）。
 * 无权限时不发请求、不渲染卡片，避免 403 与 denied 审计噪声；catch 兜底保留（防矩阵调整/旧会话）。 */
const canReadSettings = computed(() => auth.can('settings:read'))
const canWriteSettings = computed(() => auth.can('settings:*'))
const aiProvider = ref<AiProvider | null>(null)
const notifyTimes = ref<NotifySchedule | null>(null)
const notifySaving = ref(false)

async function refreshAiProvider() {
  if (!canReadSettings.value) return
  try {
    aiProvider.value = await getAiProvider()
  } catch {
    // 离线 / 会话失效：保持未加载态，区块显示加载中提示
  }
}

async function refreshNotify() {
  if (!canReadSettings.value) return
  try {
    notifyTimes.value = await getNotifySchedule()
  } catch {
    // 同上：不伪造默认值
  }
}

// 旧会话（升级前登录，session 无 permissions 字段）在 401 单飞刷新后权限补全：
// 卡片从隐藏翻为渲染时补拉数据，避免停在「加载中…」直到手动刷新页面。
watch(canReadSettings, (ok) => {
  if (ok) {
    void refreshAiProvider()
    void refreshNotify()
  }
})

async function onSaveNotify() {
  if (!notifyTimes.value || notifySaving.value || !offline.online) return
  notifySaving.value = true
  try {
    notifyTimes.value = await updateNotifySchedule(notifyTimes.value)
    toast.push('提醒时段已保存：keeper 下一轮巡检按新时刻执行', 'info')
  } catch (err) {
    toast.pushError(err, '提醒时段保存失败（写配置需 settings:* 权限）')
  } finally {
    notifySaving.value = false
  }
}

const tplTitle = ref('')
const tplRecur = ref<Recur>('daily')
const tplType = ref<LogType>('todo')
const tplWeekday = ref(0)
const tplSaving = ref(false)

const recurOptions: { value: Recur; label: string }[] = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
]
const typeOptions = LOG_TYPES.map((t) => ({ value: t, label: LOG_TYPE_META[t].label }))

function recurText(t: Template): string {
  return t.recur === 'daily' ? '每天' : `每周 · ${WEEKDAYS[t.weekday ?? 0]}`
}

async function onAddTemplate() {
  if (!tplTitle.value.trim()) {
    toast.push('模板标题不能为空', 'danger')
    return
  }
  tplSaving.value = true
  try {
    await createTemplate({
      title: tplTitle.value.trim(),
      recur: tplRecur.value,
      type: tplType.value,
      weekday: tplRecur.value === 'weekly' ? tplWeekday.value : null,
    })
    await refreshTemplates()
    tplTitle.value = ''
    toast.push('重复任务模板已创建')
  } catch (err) {
    toast.pushError(err, '创建失败')
  } finally {
    tplSaving.value = false
  }
}

async function onToggle(t: Template) {
  try {
    await updateTemplate(t.id, { active: !t.active })
    await refreshTemplates()
    toast.push(t.active ? '模板已暂停' : '模板已启用', 'info')
  } catch (err) {
    toast.pushError(err, '操作失败')
  }
}

async function onDelete(t: Template) {
  if (!window.confirm(`删除模板「${t.title}」？已生成的记录不受影响。`)) return
  try {
    await deleteTemplate(t.id)
    await refreshTemplates()
    toast.push('模板已删除', 'info')
  } catch (err) {
    toast.pushError(err, '删除失败')
  }
}

async function onRun() {
  try {
    const result = await runTemplates()
    // 物化经双写桥生成 tasks 行（D-10）：成功后补刷 feed + 快照
    void taskStore.refreshToday(ov.snapDate ?? undefined)
    void ov.refresh()
    toast.push(
      result.created ? `已生成 ${result.created} 条今日重复任务` : '今日重复任务均已存在',
      'info',
    )
  } catch (err) {
    toast.pushError(err, '生成失败')
  }
}
</script>

<template>
  <div class="grid gap-6 lg:grid-cols-2">
    <div v-if="isCockpit" class="page-hud lg:col-span-2">
      <SigScope :items="scopeItems" label="TPL·SCOPE" @select="onScopeSelect" />
      <HudSysbar :segments="sysSegments" @select="onSysSelect" />
    </div>

    <GlassCard :level="2" class="stagger-in p-6">
      <h3 class="mt-0 text-base font-semibold">外观</h3>
      <p class="settings-desc">暗色为主视觉（白字高对比），亮色模式单独校准控件配色。</p>
      <Segmented :model-value="theme" :options="themeOptions" @update:model-value="setTheme" />
      <p class="settings-desc mt-4">
        驾驶舱：HUD 角标 / 扫描线 / 等宽遥测数字 + 全息地平线背景；标准：原玻璃拟态风格 + 粒子星云。
      </p>
      <Segmented :model-value="mode" :options="modeOptions" @update:model-value="setMode" />
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6" style="--i: 1">
      <h3 class="mt-0 text-base font-semibold">数据</h3>
      <div class="flex flex-col gap-3 text-sm settings-desc">
        <div class="flex justify-between">
          <span>今日任务</span>
          <span class="font-semibold stat-value-inline">{{ todayTotal ?? '—' }} 条</span>
        </div>
        <div class="flex justify-between">
          <span>存储引擎</span>
          <span>SQLite · 本地优先</span>
        </div>
        <div class="flex justify-between">
          <span>数据文件</span>
          <span class="truncate">backend/data/worklog_data.db</span>
        </div>
      </div>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 1">
      <div class="mb-1 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">排名与评分（运营度量）</h3>
        <button
          v-if="canWriteSettings"
          class="btn-glow btn-sm"
          type="button"
          :disabled="rankSaving || !offline.online || !rankWeights"
          @click="onSaveRanking"
        >
          {{ rankSaving ? '保存中…' : '保存' }}
        </button>
      </div>
      <p class="settings-desc">
        §七 四项归一化分（0-100）按权重加权得总分；快照随评分一起留权重痕迹，改权重只影响之后的计算。
        写配置需 settings:*（仅管理员；单机模式默认具备）。
      </p>
      <template v-if="rankWeights">
        <div class="mb-4">
          <span class="field-label">评分开关</span>
          <Segmented
            v-if="canWriteSettings"
            v-model="rankEnabledChoice"
            :options="rankEnabledOptions"
          />
          <p v-else class="settings-desc m-0">
            {{ rankEnabledChoice === 'on' ? '已启用' : '已停用' }}（只读，调整需 settings:*）
          </p>
        </div>
        <div class="grid gap-3 md:grid-cols-4">
          <div v-for="row in RANK_WEIGHT_FIELDS" :key="row.key">
            <label class="field-label" :for="`rank-w-${row.key}`">
              {{ row.label }}（{{ row.hint }}）
            </label>
            <input
              :id="`rank-w-${row.key}`"
              v-model.number="rankWeights[row.key]"
              class="field-input"
              type="number"
              min="0"
              max="100"
              :disabled="!canWriteSettings"
            />
          </div>
        </div>
        <div class="mt-3 flex items-center gap-3">
          <span class="settings-desc m-0">
            合计
            <b :class="{ 'text-rose-400': rankWeightSum !== 100 }">{{ rankWeightSum }}</b>
            / 100
          </span>
          <button
            v-if="canWriteSettings"
            class="btn-glow btn-ghost btn-sm"
            type="button"
            @click="onResetWeights"
          >
            恢复默认
          </button>
        </div>
      </template>
      <p v-else class="settings-desc">配置加载中…（离线或后端不可用时不可编辑）</p>
    </GlassCard>

    <GlassCard v-if="canReadSettings" :level="2" class="stagger-in p-6" style="--i: 2">
      <div class="mb-1 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">AI Provider（只读）</h3>
        <span v-if="aiProvider" class="proj-chip">
          {{ aiProvider.configured ? '已配置' : '未配置' }}
        </span>
      </div>
      <p class="settings-desc">
        provider 真值来自后端 .env（OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL）；
        网页不写 key（D-18），轮换密钥请改 .env 后重启后端。
      </p>
      <div v-if="aiProvider" class="flex flex-col gap-3 text-sm settings-desc">
        <div class="flex justify-between gap-3">
          <span>基址</span>
          <span class="truncate font-semibold">{{ aiProvider.base_url }}</span>
        </div>
        <div class="flex justify-between gap-3">
          <span>模型</span>
          <span class="font-semibold">{{ aiProvider.model }}</span>
        </div>
        <div class="flex justify-between gap-3">
          <span>API Key</span>
          <span class="font-semibold">{{
            aiProvider.configured ? aiProvider.key_masked : '未配置'
          }}</span>
        </div>
      </div>
      <p v-else class="settings-desc">
        provider 信息加载中…（离线时不可读；无 settings:read 权限的角色不渲染本卡）
      </p>
    </GlassCard>

    <GlassCard v-if="canReadSettings" :level="2" class="stagger-in p-6" style="--i: 2">
      <div class="mb-1 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">提醒时段（每日作业）</h3>
        <button
          v-if="canWriteSettings"
          class="btn-glow btn-sm"
          type="button"
          :disabled="notifySaving || !offline.online || !notifyTimes"
          @click="onSaveNotify"
        >
          {{ notifySaving ? '保存中…' : '保存' }}
        </button>
      </div>
      <p class="settings-desc">
        逾期提醒与复盘提醒的到点时刻（本地时区）；keeper 每轮读取本配置，保存后下一轮巡检即生效。
        写配置需 settings:*（仅管理员）。
      </p>
      <template v-if="notifyTimes">
        <div class="grid gap-3 md:grid-cols-2">
          <div>
            <label class="field-label" for="notify-overdue">逾期提醒</label>
            <input
              id="notify-overdue"
              v-model="notifyTimes.overdue_at"
              class="field-input"
              type="time"
              :disabled="!canWriteSettings"
            />
          </div>
          <div>
            <label class="field-label" for="notify-review">复盘提醒</label>
            <input
              id="notify-review"
              v-model="notifyTimes.review_reminder_at"
              class="field-input"
              type="time"
              :disabled="!canWriteSettings"
            />
          </div>
        </div>
        <p class="settings-desc">默认 09:30 / 18:30；非法时刻由服务端收敛回默认。</p>
      </template>
      <p v-else class="settings-desc">时段配置加载中…（离线时不可读；无 settings:read 权限的角色不渲染本卡）</p>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 2">
      <h3 class="mt-0 text-base font-semibold">视觉特效</h3>
      <p class="settings-desc">
        全特效：粒子星云背景 + GSAP 动画 + 图表动效；轻量：保留动画编排，背景回落 CSS 极光；
        关闭：静止界面。自动模式按设备性能与系统「减弱动态效果」设置判级。
      </p>
      <Segmented :model-value="fxSetting" :options="fxOptions" @update:model-value="onFxChange" />
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 3">
      <h3 class="mt-0 text-base font-semibold">驾驶舱音效</h3>
      <p class="settings-desc">
        仅驾驶舱模式生效。音量四档（OFF → 1/3 → 2/3 → 3/3）与 M 键 / 总览 SND 灯段同源；
        音高与音色即时生效，失败 / 冲突告警联动双脉冲音。
      </p>
      <div class="flex flex-col gap-4">
        <div>
          <span class="field-label">音量</span>
          <Segmented
            :model-value="soundLevel"
            :options="soundLevelOptions"
            @update:model-value="onSoundLevel"
          />
        </div>
        <div class="grid gap-4 md:grid-cols-2">
          <div>
            <span class="field-label">音高</span>
            <Segmented
              :model-value="String(tuning.pitch)"
              :options="pitchOptions"
              @update:model-value="onPitchChange"
            />
          </div>
          <div>
            <span class="field-label">音色</span>
            <Segmented
              :model-value="String(tuning.tone)"
              :options="toneOptions"
              @update:model-value="onToneChange"
            />
          </div>
        </div>
        <div class="flex items-center gap-3">
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="playSound('confirm')">
            试听
          </button>
          <span class="settings-desc m-0">零音频资产 · WebAudio 实时合成</span>
        </div>
      </div>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 3">
      <div class="mb-4 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">重复任务模板</h3>
        <button class="btn-glow btn-ghost btn-sm" type="button" @click="onRun">
          立即生成今日任务
        </button>
      </div>
      <p class="settings-desc">
        定义每天 / 每周固定事项，打开看板或刷新时自动补齐今日缺失的实例任务。
      </p>

      <div class="mb-5 grid gap-4 md:grid-cols-[1.4fr_auto_auto_auto]">
        <div>
          <label class="field-label" for="tpl-title">模板标题</label>
          <input
            id="tpl-title"
            v-model="tplTitle"
            class="field-input"
            placeholder="例如：每日站会"
          />
        </div>
        <div>
          <span class="field-label">重复规则</span>
          <Segmented v-model="tplRecur" :options="recurOptions" />
        </div>
        <div v-if="tplRecur === 'weekly'">
          <label class="field-label" for="tpl-weekday">星期</label>
          <select id="tpl-weekday" v-model.number="tplWeekday" class="field-input w-28">
            <option v-for="(w, i) in WEEKDAYS" :key="w" :value="i">{{ w }}</option>
          </select>
        </div>
        <div>
          <span class="field-label">默认状态</span>
          <Segmented v-model="tplType" :options="typeOptions" />
        </div>
        <div class="flex items-end">
          <button
            class="btn-glow btn-sm tpl-add"
            type="button"
            :disabled="tplSaving"
            @click="onAddTemplate"
          >
            添加模板
          </button>
        </div>
      </div>

      <div v-if="templates.length" class="flex flex-col gap-2">
        <div v-for="t in templates" :key="t.id" class="tpl-row">
          <span class="min-w-0 flex-1 truncate text-sm font-semibold">{{ t.title }}</span>
          <span class="proj-chip">{{ recurText(t) }}</span>
          <span class="proj-chip">{{ LOG_TYPE_META[t.type as LogType]?.label ?? t.type }}</span>
          <button class="btn-glow btn-ghost btn-sm" type="button" @click="onToggle(t)">
            {{ t.active ? '暂停' : '启用' }}
          </button>
          <button class="btn-glow btn-ghost btn-sm log-delete" type="button" @click="onDelete(t)">
            删除
          </button>
        </div>
      </div>
      <div v-else class="empty-state">
        <p class="m-0">还没有重复任务模板，添加一个开启自动化工作流</p>
      </div>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 4">
      <h3 class="mt-0 text-base font-semibold">关于</h3>
      <p class="settings-desc">
        WorkAi v1.0.1 · Vue 3 + Vite + TypeScript + Tailwind CSS v4 / FastAPI + SQLite。
        已内置：计时与专注统计、优先级与截止日、标签与链接、子任务、看板拖拽、时间轴、
        重复任务模板、自动化规则引擎（触发器 → 条件 → 动作，支持试运行与运行历史）、 AI 简报 / 建议
        / 报告、命令面板（Ctrl+K）、PWA 安装与离线同步队列、每日复盘与周报月报、
        知识库与分享短链、经验素材库、运营度量（评分卡 + 计数卡）、
        Android（Capacitor）、桌面精灵（Electron）与 Docker 一键部署。 版本历史见
        CHANGELOG.md，迭代流程见 docs/RELEASE.md，部署运维见 docs/DEPLOYMENT.md。
      </p>
    </GlassCard>
  </div>
</template>
