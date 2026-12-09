<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

/**
 * 登录页（M4a 前端对接）：顶级路由，不进入 DefaultLayout。
 *
 * 通过公开 GET /auth/mode 区分形态：
 * - on：显示登录表单；成功后按 user.must_change_password 分流 /change-password（M-15）；
 * - off：单机形态没有可登录账号，直接给「进入工作台」入口；
 * - unknown（后端离线）：同样放行，保住本地优先（需求 13）。
 */
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()

const username = ref('')
const password = ref('')
const loading = ref(false)
const errorMsg = ref('')

/** 来源页：守卫跳转时写入 ?redirect=；无来源时按本人偏好直达默认首屏（M4b-E）。 */
const redirect = computed(() => {
  const q = route.query.redirect
  return typeof q === 'string' && q.startsWith('/') && !q.startsWith('//') ? q : auth.homePath
})

onMounted(() => {
  void auth.ensureModeLoaded()
  if (auth.isAuthed && !auth.mustChangePassword) void router.replace(redirect.value)
})

async function onSubmit() {
  if (loading.value) return
  const name = username.value.trim()
  if (!name || !password.value) {
    errorMsg.value = '请输入用户名与密码'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    await auth.login(name, password.value)
    toast.push('登录成功', 'success')
    if (auth.mustChangePassword) await router.replace('/change-password')
    else await router.replace(redirect.value)
  } catch (err) {
    // 失败一律 401 + 统一文案（后端防枚举），直接展示服务端原因
    errorMsg.value = err instanceof Error && err.message ? err.message : '登录失败'
  } finally {
    loading.value = false
  }
}

function enterLocalMode() {
  void router.replace(redirect.value)
}
</script>

<template>
  <div class="login-wrap">
    <div class="login-aurora" aria-hidden="true"></div>

    <GlassCard :level="2" class="login-card">
      <div class="login-brand">
        <span class="login-logo" aria-hidden="true">W</span>
        <div>
          <h1 class="login-title">WorkAi</h1>
          <p class="login-subtitle">本地优先的智能工作流</p>
        </div>
      </div>

      <template v-if="auth.modeOn">
        <form class="login-form" @submit.prevent="onSubmit">
          <label class="field-label" for="login-username">用户名</label>
          <input
            id="login-username"
            v-model="username"
            class="field-input"
            autocomplete="username"
            placeholder="请输入用户名"
            autofocus
          />

          <label class="field-label" for="login-password">密码</label>
          <input
            id="login-password"
            v-model="password"
            type="password"
            class="field-input"
            autocomplete="current-password"
            placeholder="请输入密码"
          />

          <p v-if="errorMsg" class="login-error" role="alert">{{ errorMsg }}</p>

          <GlowButton type="submit" :loading="loading" class="login-submit">登录</GlowButton>
        </form>
        <p class="login-note">连续失败将临时锁定账号；忘记密码请联系管理员重置。</p>
      </template>

      <template v-else-if="auth.mode === 'off'">
        <p class="login-note login-note-lead">
          当前为单机模式（未启用登录），无需账号即可使用全部本地功能。
        </p>
        <GlowButton class="login-submit" @click="enterLocalMode">进入工作台</GlowButton>
      </template>

      <template v-else>
        <p class="login-note login-note-lead">正在检测登录模式…</p>
        <GlowButton class="login-submit" variant="ghost" @click="enterLocalMode">
          直接进入
        </GlowButton>
      </template>

      <p class="login-foot">数据保存在本机 · 退出登录只清令牌，不删数据</p>
    </GlassCard>
  </div>
</template>

<style scoped>
.login-wrap {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
  overflow: hidden;
  background:
    radial-gradient(60% 50% at 50% 0%, var(--aurora-2), transparent 70%),
    radial-gradient(45% 40% at 85% 80%, var(--aurora-3), transparent 70%), var(--bg-base);
}

.login-aurora {
  position: absolute;
  inset: -20%;
  background: radial-gradient(30% 30% at 30% 30%, var(--aurora-1), transparent 70%);
  pointer-events: none;
}

.login-card {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 420px;
  padding: 32px 28px;
}

.login-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 26px;
}

.login-logo {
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

.login-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.4px;
  color: var(--text-primary);
}

.login-subtitle {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--text-muted);
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.login-form .field-label {
  margin-top: 6px;
}

.login-error {
  margin: 6px 0 0;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--danger) 35%, transparent);
  color: var(--danger);
  font-size: 13px;
}

.login-submit {
  width: 100%;
  margin-top: 14px;
}

.login-note {
  margin: 16px 0 0;
  color: var(--text-muted);
  font-size: 12px;
  line-height: 1.7;
}

.login-note-lead {
  margin-top: 4px;
  color: var(--text-secondary);
  font-size: 13px;
}

.login-foot {
  margin: 22px 0 0;
  padding-top: 14px;
  border-top: 1px solid var(--glass-border);
  color: var(--text-muted);
  font-size: 11px;
  text-align: center;
}
</style>
