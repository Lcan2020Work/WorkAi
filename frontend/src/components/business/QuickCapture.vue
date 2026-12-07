<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import { isQueuedError } from '@/api/client'
import { createCapture } from '@/api/info'
import GlassCard from '@/components/ui/GlassCard.vue'
import { useOverviewStore } from '@/stores/overview'
import { useToastStore } from '@/stores/toast'
import { modalEnter, modalLeave } from '@/utils/motion'

/**
 * 页面内快速收集（M2-B，`Ctrl+Shift+Space`，工作中心 §二.1 capture 卡的 UI 落点）。
 *
 * - **Web 形态：窗口 keydown**（任意页面可用）；**桌面端：主进程 globalShortcut**（M2-C）——
 *   OS 级全局键会把按键拦在应用外，页面收不到 keydown，所以改为订阅 `onCaptureHotkey`
 *   事件；两处都只管开关弹窗，录入链路完全相同。
 * - Escape 两端共用（仍走页面 keydown）；`useCockpitKeys` 只响应无修饰单键，组合键照常放行。
 * - 离线同样可用：`createCapture` 被拦截器统一入队（D-19 只禁跨表动作，录入不禁）。
 * - 录入后只刷新 `/overview`（inbox 计数卡），列表页自己会在进入时拉取。
 */
const toast = useToastStore()
const ov = useOverviewStore()

/** 桌面端能力判定在 setup 时求值：preload 在页面脚本前注入，此刻已就位。 */
const desktopHotkey = typeof window.workai?.onCaptureHotkey === 'function'

const open = ref(false)
const draft = ref('')
const saving = ref(false)
const inputEl = ref<HTMLTextAreaElement | null>(null)

function show() {
  open.value = true
  void nextTick(() => inputEl.value?.focus())
}

function close() {
  open.value = false
  draft.value = ''
}

function toggle() {
  if (open.value) close()
  else show()
}

function onWindowKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && open.value) {
    close()
    return
  }
  // 桌面端组合键已被 globalShortcut 拦截（走 onCaptureHotkey），页面内不再重复监听
  if (!desktopHotkey && e.ctrlKey && e.shiftKey && e.code === 'Space') {
    e.preventDefault()
    toggle()
  }
}

let unsubscribeHotkey: (() => void) | null = null

onMounted(() => {
  if (desktopHotkey) unsubscribeHotkey = window.workai?.onCaptureHotkey(toggle) ?? null
  window.addEventListener('keydown', onWindowKeydown)
})
onBeforeUnmount(() => {
  if (unsubscribeHotkey) {
    unsubscribeHotkey()
    unsubscribeHotkey = null
  }
  window.removeEventListener('keydown', onWindowKeydown)
})

async function submit() {
  const content = draft.value.trim()
  if (!content || saving.value) return
  const isLink = /^https?:\/\//i.test(content)
  saving.value = true
  try {
    await createCapture({
      kind: isLink ? 'link' : 'text',
      content,
      url: isLink ? content : null,
    })
    toast.push('已记下，稍后处理', 'info')
    close()
    void ov.refresh()
  } catch (err) {
    if (isQueuedError(err)) {
      // 拦截器已入队：关窗避免重复录入，等联网补传
      close()
    } else {
      toast.pushError(err, '记录失败')
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Transition :css="false" appear @enter="modalEnter" @leave="modalLeave">
    <div v-if="open" class="modal-mask" @click.self="close">
      <GlassCard :level="3" class="w-full max-w-lg p-6" data-testid="quick-capture">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="m-0 text-base font-semibold">快速收集</h3>
          <span class="text-xs text-[var(--text-muted)]">Ctrl+Shift+Space · Esc 关闭</span>
        </div>
        <textarea
          ref="inputEl"
          v-model="draft"
          class="field-input w-full"
          rows="3"
          placeholder="灵感、链接、待整理的一切……（回车提交）"
          :disabled="saving"
          @keydown.enter.exact.prevent="submit"
        ></textarea>
        <div class="mt-3 flex items-center gap-2">
          <button
            class="btn-glow btn-primary btn-sm"
            type="button"
            :disabled="saving || !draft.trim()"
            @click="submit"
          >
            {{ saving ? '记录中…' : '记下' }}
          </button>
          <span class="text-xs text-[var(--text-muted)]">
            存入收件箱（status=pending），到 /inbox 再整理
          </span>
        </div>
      </GlassCard>
    </div>
  </Transition>
</template>