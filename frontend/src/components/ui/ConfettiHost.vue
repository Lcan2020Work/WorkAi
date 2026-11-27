<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

import { CONFETTI_EVENT } from '@/utils/fx'

interface Particle {
  x: number
  y: number
  vx: number
  vy: number
  life: number
  ttl: number
  size: number
  color: string
  rot: number
  vr: number
}

const COLORS = ['#22d3ee', '#6366f1', '#a78bfa', '#34d399', '#fbbf24', '#fb7185']

const canvas = ref<HTMLCanvasElement | null>(null)
let ctx: CanvasRenderingContext2D | null = null
let particles: Particle[] = []
let raf = 0

function resize() {
  const c = canvas.value
  if (!c) return
  const dpr = window.devicePixelRatio || 1
  c.width = window.innerWidth * dpr
  c.height = window.innerHeight * dpr
  ctx = c.getContext('2d')
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0)
}

function burst() {
  const w = window.innerWidth
  const h = window.innerHeight
  for (let i = 0; i < 130; i++) {
    const angle = Math.random() * Math.PI * 2
    const speed = 3 + Math.random() * 8
    particles.push({
      x: w / 2,
      y: h * 0.32,
      vx: Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed - 3,
      life: 0,
      ttl: 80 + Math.random() * 60,
      size: 4 + Math.random() * 5,
      color: COLORS[i % COLORS.length],
      rot: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 0.3,
    })
  }
  if (!raf) tick()
}

function tick() {
  const c = canvas.value
  if (!c || !ctx) return
  ctx.clearRect(0, 0, window.innerWidth, window.innerHeight)
  particles = particles.filter((p) => p.life < p.ttl && p.y < window.innerHeight + 40)
  for (const p of particles) {
    p.vy += 0.14
    p.vx *= 0.99
    p.x += p.vx
    p.y += p.vy
    p.rot += p.vr
    p.life++
    ctx.save()
    ctx.globalAlpha = Math.max(0, 1 - p.life / p.ttl)
    ctx.translate(p.x, p.y)
    ctx.rotate(p.rot)
    ctx.fillStyle = p.color
    ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size * 0.62)
    ctx.restore()
  }
  if (particles.length) {
    raf = requestAnimationFrame(tick)
  } else {
    ctx.clearRect(0, 0, window.innerWidth, window.innerHeight)
    raf = 0
  }
}

onMounted(() => {
  resize()
  window.addEventListener(CONFETTI_EVENT, burst)
  window.addEventListener('resize', resize)
})

onBeforeUnmount(() => {
  window.removeEventListener(CONFETTI_EVENT, burst)
  window.removeEventListener('resize', resize)
  cancelAnimationFrame(raf)
})
</script>

<template>
  <canvas ref="canvas" class="confetti-canvas" aria-hidden="true"></canvas>
</template>
