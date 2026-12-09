<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import GlassCard from '@/components/ui/GlassCard.vue'
import Segmented from '@/components/ui/Segmented.vue'
import { getKbStatsSummary, getRanking } from '@/api/metrics'
import {
  getPreferences,
  getProfile,
  getUsageCounts,
  updatePreferences,
  updateProfile,
} from '@/api/me'
import { useToastStore } from '@/stores/toast'
import type { DocumentStatsSummary, Ranking } from '@/types/metrics'
import type { DefaultPage, Preferences, Profile, UsageCounts } from '@/types/me'

/**
 * 个人中心（M4b-E，AI助手与数据管理 §七 / §九）：
 * 档案（自助字段白名单）+ 偏好（users.ext：默认首屏 / 提醒时间）+ 成就与用量
 * （复用 /ranking 评分卡 + /kb/stats/summary 计数卡 + 本人行数切片）。
 *
 * 读失败（离线 / 未登录）保持「—」占位，绝不伪造数据；写失败按服务端原因提示。
 * 写接口幂等：断网时由 client 拦截器进离线队列，联网后补传（ADR-004）。
 */
const toast = useToastStore()

const profile = ref<Profile | null>(null)
const prefsLoaded = ref(false)
const cardOrder = ref<string[]>([])
const pageChoice = ref<DefaultPage>('/overview')
const reminderTime = ref('09:30')
const usage = ref<UsageCounts | null>(null)
const ranking = ref<Ranking | null>(null)
const kbStats = ref<DocumentStatsSummary | null>(null)

const form = ref({ display_name: '', email: '', phone: '', job_title: '', avatar: '' })
const savingProfile = ref(false)
const savingPrefs = ref(false)

const roleLabel: Record<string, string> = {
  member: '成员',
  leader: '组长',
  boss: '老板',
  admin: '管理员',
  super_admin: '超级管理员',
}
const pageOptions: { value: DefaultPage; label: string }[] = [
  { value: '/overview', label: '总览' },
  { value: '/tasks/today', label: '今日任务' },
  { value: '/schedule', label: '日程' },
]

const usageRows = computed(() =>
  usage.value
    ? [
        { key: 'tasks', label: '任务', value: usage.value.tasks },
        { key: 'time_entries', label: '专注记录', value: usage.value.time_entries },
        { key: 'reviews', label: '复盘', value: usage.value.reviews },
        { key: 'documents', label: '知识文档', value: usage.value.documents },
        { key: 'experiences', label: '经验素材', value: usage.value.experiences },
        { key: 'captures', label: '灵感收集', value: usage.value.captures },
        { key: 'materials', label: '资料', value: usage.value.materials },
        { key: 'events', label: '日程事件', value: usage.value.events },
      ]
    : [],
)

async function loadProfile() {
  try {
    const data = await getProfile()
    profile.value = data
    form.value = {
      display_name: data.display_name ?? '',
      email: data.email ?? '',
      phone: data.phone ?? '',
      job_title: data.job_title ?? '',
      avatar: data.avatar ?? '',
    }
  } catch {
    /* 保持占位态：离线 / 未登录时页面显示加载提示，不以 0 顶替 */
  }
}

async function loadPrefs() {
  try {
    const data = await getPreferences()
    pageChoice.value = data.default_page
    reminderTime.value = data.reminder_time
    cardOrder.value = [...data.card_order]
    prefsLoaded.value = true
  } catch {
    /* 同上 */
  }
}

async function loadMetrics() {
  await Promise.all([
    getUsageCounts()
      .then((d) => (usage.value = d))
      .catch(() => undefined),
    getRanking('week')
      .then((d) => (ranking.value = d))
      .catch(() => undefined),
    getKbStatsSummary()
      .then((d) => (kbStats.value = d))
      .catch(() => undefined),
  ])
}

onMounted(() => {
  void loadProfile()
  void loadPrefs()
  void loadMetrics()
})

async function onSaveProfile() {
  if (!profile.value || savingProfile.value) return
  savingProfile.value = true
  try {
    const saved = await updateProfile({
      display_name: form.value.display_name.trim(),
      email: form.value.email.trim() || null,
      phone: form.value.phone.trim() || null,
      job_title: form.value.job_title.trim() || null,
      avatar: form.value.avatar.trim() || null,
    })
    profile.value = saved
    toast.push('档案已保存', 'success')
  } catch (err) {
    toast.pushError(err, '档案保存失败')
  } finally {
    savingProfile.value = false
  }
}

async function onSavePrefs() {
  if (!prefsLoaded.value || savingPrefs.value) return
  savingPrefs.value = true
  try {
    const saved: Preferences = await updatePreferences({
      default_page: pageChoice.value,
      card_order: cardOrder.value,
      reminder_time: reminderTime.value || '09:30',
    })
    pageChoice.value = saved.default_page
    reminderTime.value = saved.reminder_time
    cardOrder.value = [...saved.card_order]
    toast.push('偏好已保存：下次登录将直达所选首屏', 'success')
  } catch (err) {
    toast.pushError(err, '偏好保存失败')
  } finally {
    savingPrefs.value = false
  }
}
</script>

<template>
  <div class="grid gap-6 lg:grid-cols-2">
    <GlassCard :level="2" class="stagger-in p-6">
      <div class="mb-1 flex items-center justify-between">
        <h3 class="m-0 text-base font-semibold">我的档案</h3>
        <span v-if="profile" class="proj-chip">{{ roleLabel[profile.role] ?? profile.role }}</span>
      </div>
      <p class="settings-desc">
        username 与角色为只读标识（由管理员分配）；其余字段可自助维护，保存写审计
        profile.update。
      </p>
      <template v-if="profile">
        <div class="mb-4 grid gap-3 md:grid-cols-2">
          <div>
            <span class="field-label">用户名（只读）</span>
            <div class="me-readonly">{{ profile.username }}</div>
          </div>
          <div>
            <span class="field-label">所在组（只读）</span>
            <div class="me-readonly">{{ profile.primary_group_name || '未分组' }}</div>
          </div>
          <div>
            <label class="field-label" for="me-name">显示名</label>
            <input id="me-name" v-model="form.display_name" class="field-input" maxlength="64" />
          </div>
          <div>
            <label class="field-label" for="me-job">职位</label>
            <input id="me-job" v-model="form.job_title" class="field-input" maxlength="64" />
          </div>
          <div>
            <label class="field-label" for="me-email">邮箱</label>
            <input id="me-email" v-model="form.email" class="field-input" maxlength="160" />
          </div>
          <div>
            <label class="field-label" for="me-phone">电话</label>
            <input id="me-phone" v-model="form.phone" class="field-input" maxlength="32" />
          </div>
          <div>
            <label class="field-label" for="me-avatar">头像（1-2 字符 / emoji）</label>
            <input id="me-avatar" v-model="form.avatar" class="field-input" maxlength="32" />
          </div>
        </div>
        <button
          class="btn-glow btn-sm"
          type="button"
          :disabled="savingProfile"
          @click="onSaveProfile"
        >
          {{ savingProfile ? '保存中…' : '保存档案' }}
        </button>
      </template>
      <p v-else class="settings-desc">档案加载中…（离线或未登录时不可编辑）</p>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6" style="--i: 1">
      <h3 class="mt-0 text-base font-semibold">我的偏好</h3>
      <p class="settings-desc">
        偏好写 users.ext JSON（与全局设置分离）：登录后按「默认首屏」直达，提醒时间用于个人站内提醒。
        卡片排序（card_order）随偏好一并存储，看板排布消费随后续版本生效。
      </p>
      <template v-if="prefsLoaded">
        <span class="field-label">默认首屏</span>
        <Segmented v-model="pageChoice" :options="pageOptions" />
        <label class="field-label mt-4" for="me-reminder">每日提醒时间</label>
        <input id="me-reminder" v-model="reminderTime" class="field-input w-40" type="time" />
        <div class="mt-4">
          <button
            class="btn-glow btn-sm"
            type="button"
            :disabled="savingPrefs"
            @click="onSavePrefs"
          >
            {{ savingPrefs ? '保存中…' : '保存偏好' }}
          </button>
        </div>
      </template>
      <p v-else class="settings-desc">偏好加载中…（离线或未登录时不可编辑）</p>
    </GlassCard>

    <GlassCard :level="2" class="stagger-in p-6 lg:col-span-2" style="--i: 2">
      <h3 class="mt-0 text-base font-semibold">我的成就与用量</h3>
      <p class="settings-desc">
        评分卡复用 /ranking（本周期，facts 可复算）；计数卡复用 /kb/stats/summary；
        用量为本人名下 8 张表的行数切片——口径与运营度量一致，不另造聚合。
      </p>
      <div class="grid gap-3 md:grid-cols-4">
        <div class="me-stat">
          <span class="me-stat-value">{{ ranking && ranking.enabled ? ranking.total : '—' }}</span>
          <span class="me-stat-label">
            本周评分{{ ranking && !ranking.enabled ? '（已停用）' : '' }}
          </span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ ranking?.facts.finals ?? '—' }}</span>
          <span class="me-stat-label">本周期定稿复盘</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ ranking?.facts.done ?? '—' }}</span>
          <span class="me-stat-label">本周期完成任务</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ ranking?.facts.docs ?? '—' }}</span>
          <span class="me-stat-label">本周期新建文档</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ kbStats?.views ?? '—' }}</span>
          <span class="me-stat-label">知识阅览（终身）</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ kbStats?.downloads ?? '—' }}</span>
          <span class="me-stat-label">知识下载（终身）</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ kbStats?.shares ?? '—' }}</span>
          <span class="me-stat-label">知识分享（终身）</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-value">{{ usage?.time_entries ?? '—' }}</span>
          <span class="me-stat-label">专注记录（行）</span>
        </div>
      </div>
      <div v-if="usageRows.length" class="mt-4 grid grid-cols-2 gap-2 md:grid-cols-4">
        <div v-for="row in usageRows" :key="row.key" class="me-usage-row">
          <span class="settings-desc m-0">{{ row.label }}</span>
          <span class="font-semibold">{{ row.value }}</span>
        </div>
      </div>
      <p v-else class="settings-desc">用量加载中…（离线时显示 —）</p>
    </GlassCard>
  </div>
</template>

<style scoped>
.me-readonly {
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--text-muted) 10%, transparent);
  color: var(--text-secondary);
  font-size: 13px;
}

.me-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--text-muted) 8%, transparent);
}

.me-stat-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.me-stat-label {
  font-size: 11px;
  color: var(--text-muted);
}

.me-usage-row {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--text-muted) 6%, transparent);
  font-size: 13px;
}
</style>