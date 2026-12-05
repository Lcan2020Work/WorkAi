<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import GlassCard from '@/components/ui/GlassCard.vue'
import GlowButton from '@/components/ui/GlowButton.vue'
import { useReveal } from '@/composables/useReveal'

/**
 * 未落地模块的占位页。
 *
 * 存在的意义不是「凑页面」，而是把需求编号 / 里程碑 / 计划能力当场写清楚：
 * 点进来就知道它属于哪个板块、什么时候做、要做成什么样（docs/README.md 的方向机制）。
 */
const route = useRoute()
const router = useRouter()

const title = computed(() => (route.meta.title as string) ?? '模块')
const section = computed(() => (route.meta.section as string) ?? '')
const milestone = computed(() => (route.meta.milestone as string) ?? '后续里程碑')
const planned = computed(() => (route.meta.planned as string[]) ?? [])

const pageEl = ref<HTMLElement | null>(null)
useReveal(pageEl)
</script>

<template>
  <div ref="pageEl" class="placeholder-wrap" data-reveal-root>
    <GlassCard :level="2" class="placeholder-card p-6" data-reveal>
      <div class="placeholder-head">
        <div>
          <div class="stat-label">{{ section }} · 规划中</div>
          <h2 class="placeholder-title">{{ title }}</h2>
        </div>
        <span class="milestone-wrap">
          <span class="placeholder-orbit" aria-hidden="true"><i class="orbit-dot"></i></span>
          <span class="milestone-chip">{{ milestone }}</span>
        </span>
      </div>

      <p class="placeholder-note">
        该模块尚未实现，已登记在 <code>docs/20-PLANNING/FEATURE-MATRIX.md</code> 与
        <code>docs/20-PLANNING/MILESTONES.md</code
        >，按里程碑推进——不做「菜单里有、点了白屏」的功能。
      </p>

      <ul v-if="planned.length" class="planned-list">
        <li v-for="item in planned" :key="item">
          <span class="planned-dot" aria-hidden="true"></span>
          {{ item }}
        </li>
      </ul>

      <div class="placeholder-actions">
        <GlowButton variant="ghost" @click="router.push('/overview')">回到工作总览</GlowButton>
        <RouterLink class="btn-glow btn-primary btn-sm" to="/tasks/today">先用今日任务</RouterLink>
      </div>
    </GlassCard>
  </div>
</template>
