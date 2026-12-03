<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { adoptLocalData } from '@/api/setup'
import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

/**
 * 首位超级管理员引导（M4a，权限矩阵 §2.4）：顶级路由，不进入 DefaultLayout。
 *
 * 两步：
 * 1) 创建首位超管——本人设置密码（不经临时口令流程），创建成功即登录；
 * 2) 询问「接管本机历史数据？」——「是」调既有幂等端点 /admin/adopt-local-data，
 *    「否」直接进工作台（之后可在数据管理页再次接管，§2.4 第 3 步）。
 *
 * 守卫保证：needs_bootstrap=true 时其他路径一律拉回本页；后端离线
 * （mode unknown）不放引导——离线优先（需求 13），不把用户锁在引导页。
 */
type Step = 'create' | 'adopt'

const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()

const step = ref<Step>('create')
const username = ref('')
const displayName = ref('')
const password = ref('')
const confirm = ref('')
const loading = ref(false)
const adopting = ref(false)
const errorMsg = ref('')

const createdName = computed(() => auth.displayName)

onMounted(async () => {
  // 直接访问 /setup 的兜底：已初始化或单机形态不该停在这里
  await auth.ensureModeLoaded()
  if (!auth.modeOn) {
    await router.replace('/overview')
    return
  }
  await auth.ensureBootstrapChecked()
  if (!auth.setupNeeded && !auth.isAuthed) await router.replace('/login')
})

async function onCreate() {
  if (loading.value) return
  const name = username.value.trim()
  if (!name) {
    errorMsg.value = '请输入用户名'
    return
  }
  if (password.value.length < 10) {
    errorMsg.value = '密码至少 10 位'
    return
  }
  if (password.value === name) {
    errorMsg.value = '密码不能与用户名相同'
    return
  }
  if (password.value !== confirm.value) {
    errorMsg.value = '两次输入的密码不一致'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    await auth.bootstrapSuperadmin(name, password.value, displayName.value.trim() || undefined)
    step.value = 'adopt'
  } catch (err) {
    errorMsg.value = err instanceof Error && err.message ? err.message : '创建失败'
  } finally {
    loading.value = false
  }
}

async function onAdopt() {
  if (adopting.value) return
  adopting.value = true
  errorMsg.value = ''
  try {
    const result = await adoptLocalData()
    toast.push(
      result.moved > 0 ? `已接管 ${result.moved} 条历史数据` : '没有可接管的历史数据',
      'success',
    )
    await router.replace('/overview')
  } catch (err) {
    errorMsg.value = err instanceof Error && err.message ? err.message : '接管失败，可稍后重试'
  } finally {
    adopting.value = false
  }
}

function skipAdopt() {
  if (adopting.value) return
  void router.replace('/overview')
}
</script>

<template>
  <div class="setup-wrap">
    <div class="setup-aurora" aria-hidden="true"></div>

    <GlassCard :level="2" class="setup-card">
      <div class="setup-brand">
        <span class="setup-logo" aria-hidden="true">W</span>
        <div>
          <h1 class="setup-title">初始化 WorkAi</h1>
          <p class="setup-subtitle">首次启用登录 · 创建首位超级管理员</p>
        </div>
      </div>

      <template v-if="step === 'create'">
        <p class="setup-note setup-note-lead">
          当前还没有任何可登录账号。请创建首位<b>超级管理员</b>——它将拥有全部权限，
          并负责创建其他账号。
        </p>

        <form class="setup-form" @submit.prevent="onCreate">
          <label class="field-label" for="setup-username">用户名</label>
          <input
            id="setup-username"
            v-model="username"
            class="field-input"
            autocomplete="username"
            placeholder="例如 root"
            autofocus
          />

          <label class="field-label" for="setup-display">显示名（可选）</label>
          <input
            id="setup-display"
            v-model="displayName"
            class="field-input"
            placeholder="例如 超级管理员"
          />

          <label class="field-label" for="setup-password">密码（至少 10 位）</label>
          <input
            id="setup-password"
            v-model="password"
            type="password"
            class="field-input"
            autocomplete="new-password"
            placeholder="设置登录密码"
          />

          <label class="field-label" for="setup-confirm">确认密码</label>
          <input
            id="setup-confirm"
            v-model="confirm"
            type="password"
            class="field-input"
            autocomplete="new-password"
            placeholder="再次输入密码"
          />

          <p v-if="errorMsg" class="setup-error" role="alert">{{ errorMsg }}</p>

          <GlowButton type="submit" :loading="loading" class="setup-submit">
            创建并进入
          </GlowButton>
        </form>

        <p class="setup-foot">密码只存 Argon2id 哈希 · 创建后即登录，无需再输一次</p>
      </template>

      <template v-else>
        <p class="setup-note setup-note-lead">
          首位超级管理员 <b>{{ createdName }}</b> 已创建，并已登录。
        </p>
        <p class="setup-note">
          此前单机模式产生的记录归属本机虚拟账号 local。接管后全部迁移到你的账号名下；
          选择暂不接管，local 数据保持独立，之后可在数据管理页再次执行（幂等）。
        </p>

        <p v-if="errorMsg" class="setup-error" role="alert">{{ errorMsg }}</p>

        <div class="setup-actions">
          <GlowButton :loading="adopting" class="setup-submit" @click="onAdopt">
            接管本机历史数据
          </GlowButton>
          <GlowButton variant="ghost" class="setup-submit" @click="skipAdopt">
            暂不接管，直接进入
          </GlowButton>
        </div>

        <p class="setup-foot">接管只改归属不删行 · 重复执行不会重复迁移</p>
      </template>
    </GlassCard>
  </div>
</template>

<style scoped>
.setup-wrap {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
  overflow: hidden;
  background:
    radial-gradient(60% 50% at 50% 0%, var(--aurora-2), transparent 70%),
    radial-gradient(45% 40% at 85% 80%, var(--aurora-3), transparent 70%),
    var(--bg-base);
}

.setup-aurora {
  position: absolute;
  inset: -20%;
  background: radial-gradient(30% 30% at 30% 30%, var(--aurora-1), transparent 70%);
  pointer-events: none;
}

.setup-card {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 440px;
  padding: 32px 28px;
}

.setup-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 22px;
}

.setup-logo {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  border-radius: 14px;
  background: var(--grad-brand);
  color: #fff;
  font-size: 24px;
  font-weight: 800;
  box-shadow: 0 6px 24px var(--glow-primary);
}

.setup-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.4px;
  color: var(--text-primary);
}

.setup-subtitle {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--text-muted);
}

.setup-note {
  margin: 0 0 14px;
  color: var(--text-muted);
  font-size: 12px;
  line-height: 1.7;
}

.setup-note-lead {
  color: var(--text-secondary);
  font-size: 13px;
}

.setup-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.setup-form .field-label {
  margin-top: 6px;
}

.setup-error {
  margin: 6px 0 0;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--danger) 35%, transparent);
  color: var(--danger);
  font-size: 13px;
}

.setup-actions {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 18px;
}

.setup-submit {
  width: 100%;
  margin-top: 14px;
}

.setup-actions .setup-submit {
  margin-top: 0;
}

.setup-foot {
  margin: 22px 0 0;
  padding-top: 14px;
  border-top: 1px solid var(--glass-border);
  color: var(--text-muted);
  font-size: 11px;
  text-align: center;
}
</style>