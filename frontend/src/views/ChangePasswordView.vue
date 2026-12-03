<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { changePassword } from '@/api/auth'
import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

/**
 * 首登改密 / 主动改密（M-15 前端出口，对齐权限矩阵 §2.1 与后端 change_password）。
 *
 * 后端成功后：must_change_password 清除、全部 refresh 会话撤销、旧 access 因 ver
 * 变化立即失效（relogin_required）——所以本页成功后**必须清会话回登录页**，
 * 不能假装还在登录态。
 */
const PWD_MIN_LEN = 10

const router = useRouter()
const auth = useAuthStore()
const toast = useToastStore()

const oldPassword = ref('')
const newPassword = ref('')
const confirm = ref('')
const loading = ref(false)
const errorMsg = ref('')

const forced = computed(() => auth.mustChangePassword)
const userLabel = computed(() => auth.displayName)

onMounted(() => {
  // 守卫已拦截未登录；这里兜底深链接 / 刷新页面场景
  if (!auth.isAuthed) void router.replace('/login')
})

async function onSubmit() {
  if (loading.value) return
  if (!oldPassword.value) {
    errorMsg.value = '请输入当前密码'
    return
  }
  if (newPassword.value.length < PWD_MIN_LEN) {
    errorMsg.value = `新密码至少 ${PWD_MIN_LEN} 位`
    return
  }
  if (newPassword.value === oldPassword.value) {
    errorMsg.value = '新密码不能与当前密码相同'
    return
  }
  if (auth.session?.user.username && newPassword.value === auth.session.user.username) {
    errorMsg.value = '新密码不能与用户名相同'
    return
  }
  if (newPassword.value !== confirm.value) {
    errorMsg.value = '两次输入的新密码不一致'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    await changePassword(oldPassword.value, newPassword.value)
    auth.clear()
    toast.push('密码已修改，请用新密码重新登录', 'success')
    await router.replace('/login')
  } catch (err) {
    errorMsg.value = err instanceof Error && err.message ? err.message : '修改失败'
  } finally {
    loading.value = false
  }
}

function backToLogin() {
  auth.clear()
  void router.replace('/login')
}
</script>

<template>
  <div class="pwd-wrap">
    <div class="pwd-aurora" aria-hidden="true"></div>

    <GlassCard :level="2" class="pwd-card">
      <div class="pwd-brand">
        <span class="pwd-logo" aria-hidden="true">W</span>
        <div>
          <h1 class="pwd-title">{{ forced ? '首次登录须修改密码' : '修改密码' }}</h1>
          <p class="pwd-subtitle">
            <template v-if="userLabel">当前账号：{{ userLabel }} · </template>
            修改成功后需用新密码重新登录
          </p>
        </div>
      </div>

      <p v-if="forced" class="pwd-lead">
        管理员为你设置了临时密码。为保护账号安全，请先设置新密码，完成前业务功能不可用。
      </p>

      <form class="pwd-form" @submit.prevent="onSubmit">
        <label class="field-label" for="pwd-old">当前密码</label>
        <input
          id="pwd-old"
          v-model="oldPassword"
          type="password"
          class="field-input"
          autocomplete="current-password"
          placeholder="请输入当前（临时）密码"
          autofocus
        />

        <label class="field-label" for="pwd-new">新密码</label>
        <input
          id="pwd-new"
          v-model="newPassword"
          type="password"
          class="field-input"
          autocomplete="new-password"
          :placeholder="`至少 ${PWD_MIN_LEN} 位，且不能与用户名相同`"
        />

        <label class="field-label" for="pwd-confirm">确认新密码</label>
        <input
          id="pwd-confirm"
          v-model="confirm"
          type="password"
          class="field-input"
          autocomplete="new-password"
          placeholder="再次输入新密码"
        />

        <p v-if="errorMsg" class="pwd-error" role="alert">{{ errorMsg }}</p>

        <GlowButton type="submit" :loading="loading" class="pwd-submit">确认修改</GlowButton>
      </form>

      <div class="pwd-actions">
        <button type="button" class="pwd-link" @click="backToLogin">返回登录</button>
      </div>

      <p class="pwd-foot">修改只涉及账号凭据，本地 SQLite 与 IndexedDB 数据不受影响。</p>
    </GlassCard>
  </div>
</template>

<style scoped>
.pwd-wrap {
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

.pwd-aurora {
  position: absolute;
  inset: -20%;
  background: radial-gradient(30% 30% at 30% 30%, var(--aurora-1), transparent 70%);
  pointer-events: none;
}

.pwd-card {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 460px;
  padding: 32px 28px;
}

.pwd-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 18px;
}

.pwd-logo {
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

.pwd-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: var(--text-primary);
}

.pwd-subtitle {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--text-muted);
}

.pwd-lead {
  margin: 0 0 16px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--warning) 10%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--warning) 30%, transparent);
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.pwd-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pwd-form .field-label {
  margin-top: 6px;
}

.pwd-error {
  margin: 6px 0 0;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--danger) 35%, transparent);
  color: var(--danger);
  font-size: 13px;
}

.pwd-submit {
  width: 100%;
  margin-top: 14px;
}

.pwd-actions {
  display: flex;
  justify-content: center;
  margin-top: 12px;
}

.pwd-link {
  border: none;
  background: transparent;
  color: var(--text-muted);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 3px;
}

.pwd-link:hover {
  color: var(--text-primary);
}

.pwd-foot {
  margin: 20px 0 0;
  padding-top: 14px;
  border-top: 1px solid var(--glass-border);
  color: var(--text-muted);
  font-size: 11px;
  text-align: center;
}
</style>